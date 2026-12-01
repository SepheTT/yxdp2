"""院内智能体报告正文：直接拼接各技能已核对的结果，不调用模型。

单项报告与患者综合报告都从这里出正文：
- 带作者输出格式的运行（写作、逐段等）读主线读者视图 ``run_view``：出处回执由主线核对，
  只封存了定位的病历出处也在这里读回原文；
- 逐项检查（check_items/v1）读运行保存的逐项台账：只列有问题、需人工确认、未完成的项，
  正常项只计数，依据原文用台账里已核对的引文；
- 都不是时退回运行原文，并写明本项没有逐条出处（声明了作者格式的版本不退回，标“无法核对”）。

凡运行带逐项台账，先过主线运行详情同一道校验（提交回执、原输入、台账契约），不过的单项只标
“无法核对”，不再看作者正文或运行原文，其余单项照发。逐行结果单元格里的出处只按该行自己绑定的
出处解析。流式回放、单项报告与综合报告共用这一入口。

正文里的 ``[S1]`` 与文末“引用原文”附录、``sources_json`` 一一对应，报告页据此展开原文。
正文只给药师看：不出现运行编号、英文代码或内部提示词。
"""
from __future__ import annotations

import re
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json
from app.core.log import get_logger

logger = get_logger(__name__)

STATUS_TITLES = (('issue', '发现的问题'), ('manual_required', '需人工确认'), ('not_checked', '未完成的检查项'),
                 ('no_concern', '未见问题'), ('not_applicable', '不适用'), ('out_of_scope', '不涉及'))
STATUS_LABELS = dict(issue='有问题', manual_required='需人工确认', not_checked='未完成', no_concern='未见问题',
                     not_applicable='不适用', out_of_scope='不涉及')
ROLE_LABELS = dict(object_original='病历原文', background='病历原文（参考）', local_rule_original='本院规则原文',
                   reference_original='依据资料', calculation='计算依据')
KIND_LABELS = dict(record='病历原文', record_fact='病历原文', mda_medcase='病历原文', kb='参考资料')
UNREADABLE = '本项结果暂时无法读取，请到运行记录中查看。'
UNVERIFIED = '本项结果未通过出处核对，无法核对其结论，请到运行记录中查看。'
UNFORMATTED = '本项没有按智能体设定的格式整理出结果，无法核对，请到运行记录中查看。'
NO_SOURCES = '本项结果没有逐条出处，请对照病历原文核对。'
# 内部编号与英文代码：长十六进制、UUID、带下划线的代码。按 ASCII 标识符边界识别：
# Python 的 \b 把汉字当作单词字符，代码紧贴中文时 \b 不成立。
_A, _Z = r'(?<![A-Za-z0-9_])', r'(?![A-Za-z0-9_])'
_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
_HEX = re.compile(r'(?:sha256:)?' + _A + r'[0-9a-fA-F]{24,}' + _Z)
_CODE = re.compile(r'`?' + _A + r'[a-z][a-z0-9]*(?:_[a-z0-9]+)+' + _Z + r'`?')
_UPPER_CODE = re.compile(_A + r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+' + _Z)
# 报告页把 [S1] 这类标记渲染成可点击的出处。正文里原有的同形字面标记（主线把未核对的标记
# 留作普通文本）改成全角括号，可点击编号只来自本模块按已核对结构化引用分配的编号。
_LITERAL_TAG = re.compile(r'\[(S[0-9]+)\]')
_INLINE_SOURCES = re.compile(r'【出处：([^】]*)】')
_EMPTY_BRACKETS = re.compile(r'[（(]\s*[，,、；;]*\s*[）)]')


def _reasons() -> dict[str, str]:
    from app.services.evidence_floor_service import ITEM_REASONS
    return ITEM_REASONS


def _defuse(text: Any) -> str:
    return _LITERAL_TAG.sub(r'［\1］', str(text if text is not None else ''))


def plain(text: Any) -> str:
    """药师可读的正文：翻译已知代码，去掉编号和其余英文代码；原有的 [S1] 字面标记不可点击。"""
    return _clean(_defuse(text))


def _clean(text: Any) -> str:
    from app.services.result_display import reader_text
    from app.services.skill_result_view_service import attention_text

    value = attention_text(reader_text(text))
    reasons = _reasons()
    value = _CODE.sub(lambda m: reasons.get(m[0].strip('`'), ''), value)
    value = _UPPER_CODE.sub('', _HEX.sub('', _UUID.sub('', value)))
    value = _EMPTY_BRACKETS.sub('', value)
    value = re.sub(r'[ \t]{2,}', ' ', value)
    return re.sub(r'([，、；])\1+', r'\1', value).strip(' ，、；')


def failure_reason(error: Any) -> str:
    """单项失败原因：只留其中的中文说明。"""
    text = str(error or '').strip()
    message = re.search(r"""['"]message['"]\s*:\s*['"]([^'"]+)['"]""", text)
    if message:
        text = message[1]
    text = plain(text)
    if not re.search(r'[㐀-鿿]', text):
        return '运行未完成。'
    return text if text.endswith(('。', '！', '？')) else text + '。'


class SourceBook:
    """整份报告共用的引用编号：同一段原文只编一次号。"""

    def __init__(self) -> None:
        self.entries: list[tuple[str, dict]] = []
        self._keys: dict[tuple, str] = {}

    def add(self, source: dict) -> str | None:
        quote = str(source.get('quote') or '').strip()
        if not quote:
            return None
        key = (source.get('source_ref'), quote)
        if key in self._keys:
            return self._keys[key]
        number = f'S{len(self.entries) + 1}'
        self._keys[key] = number
        self.entries.append((number, {**source, 'quote': quote}))
        return number

    def tags(self, numbers) -> str:
        return ''.join(f'[{n}]' for n in dict.fromkeys(n for n in numbers if n))

    def appendix(self) -> list[str]:
        if not self.entries:
            return []
        lines = ['## 引用原文']
        for number, source in self.entries:
            where = source.get('where') or ''
            lines.append(f"[{number}] {source.get('label') or '原文'}" + (f'（{where}）' if where else ''))
            # 原文自带 Markdown 标题，转义后不进入报告的标题层级。
            lines.append(re.sub(r'(?m)^(#+)', r'//\1', source['quote']))
            lines.append('')
        return lines

    def sources_json(self) -> dict:
        keep = ('source_kind', 'role', 'provider', 'document_name', 'document_id', 'library_file_id', 'page_no',
                'quote', 'source_ref',
                'version_id', 'parse_run_id',
                'unit_id', 'locator', 'original_locations', 'encounter_id', 'source_date', 'basis_status',
                'quality', 'scan_origin', 'page_handwriting_signal', 'original_page_url', 'start', 'end')
        return {number: {k: source.get(k) for k in keep if source.get(k) is not None}
                for number, source in self.entries}


def _library_file_id(raw: dict) -> str | None:
    from urllib.parse import parse_qs, urlparse

    lookup = raw.get('reference_lookup') if isinstance(raw.get('reference_lookup'), dict) else {}
    entry = lookup.get('review_entry') if isinstance(lookup.get('review_entry'), dict) else {}
    if not isinstance(entry.get('href'), str):
        return None
    ids = parse_qs(urlparse(entry['href']).query).get('file_id') or []
    return ids[0] if len(ids) == 1 else None


def _where(source: dict) -> str:
    parts = [str(source.get('document_name') or '').strip()]
    if source.get('source_date'):
        parts.append(str(source['source_date']))
    if isinstance(source.get('page_no'), int):
        parts.append(f"第{source['page_no']}页")
    return ' '.join(p for p in parts if p)


def _source(raw: dict, *, label: str, encounter_id: str | None) -> dict:
    source = {k: raw.get(k) for k in ('source_kind', 'role', 'document_name', 'document_id', 'page_no', 'source_ref',
                                      'version_id',
                                      'parse_run_id', 'unit_id', 'locator', 'original_locations', 'source_date',
                                      'basis_status', 'quality', 'scan_origin', 'page_handwriting_signal',
                                      'start', 'end')}
    locator = raw.get('locator') if isinstance(raw.get('locator'), dict) else {}
    source['version_id'] = source.get('version_id') or locator.get('version_id')
    source['unit_id'] = source.get('unit_id') or locator.get('unit_id')
    source['original_page_url'] = raw.get('original_page_url') or raw.get('original_source_url')
    # 本院资料（受限）只记资料库文件编号，读取报告时按当前读者重新核对能否查看；
    # 依据的角色与资料提供方一并记下，读取时据此判定出处是否指向受保护对象。
    source['library_file_id'] = _library_file_id(raw)
    lookup = raw.get('reference_lookup') if isinstance(raw.get('reference_lookup'), dict) else {}
    source['provider'] = lookup.get('provider')
    source['quote'] = raw.get('quote') or raw.get('excerpt') or ''
    source['encounter_id'] = encounter_id
    source['label'] = label
    source['where'] = _where(source)
    return source


def _user_role(conn, user_id: str) -> str:
    row = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (user_id,)) or {}
    return str(row.get('role') or 'member')


def _record_label(conn, report: dict) -> str:
    version_id = ((report or {}).get('encounter_ref') or {}).get('version_id')
    if not version_id:
        return ''
    try:
        from app.services.patient_record_report_presentation import record_identity
        return record_identity(conn, version_id)['label']
    except Exception:  # 身份只是页眉，读不到不影响正文
        return ''


# ---- 作者输出格式（写作、逐段等）：主线读者视图 ----

def _author_lines(view: dict, book: SourceBook, *, level: int, encounter_id: str | None,
                  read_excerpt=None) -> list[str]:
    """``read_excerpt`` 读回只封存了定位的病历出处（主线 writing_excerpt_reader，同一套权限与校验）。"""
    refs = view.get('refs') or {}
    numbers: dict[str, str | None] = {}

    def number(ref_id: str) -> str | None:
        if ref_id not in numbers:
            ref = refs.get(ref_id)
            label = KIND_LABELS.get(str((ref or {}).get('source_kind') or ''), '病历原文')
            if isinstance(ref, dict) and ref.get('document_name') and label == '参考资料':
                label = f"参考资料《{ref['document_name']}》"
            if isinstance(ref, dict) and not (ref.get('quote') or ref.get('excerpt')) and read_excerpt:
                try:
                    ref = {**ref, 'quote': read_excerpt(ref) or ''}
                except Exception:
                    ref = dict(ref)
            numbers[ref_id] = book.add(_source(ref, label=label, encounter_id=encounter_id)) if isinstance(ref, dict) else None
        return numbers[ref_id]

    def inline(match, allowed) -> str:
        ids = [r.strip() for r in re.split('[、,，]', match[1]) if r.strip()]
        if allowed is not None:
            # 只认本行自己绑定的出处；别处的出处编号不链接，直接去掉。
            ids = [r for r in ids if r in allowed]
            if not ids:
                return ''
        return book.tags(number(r) for r in ids) or '（出处原文暂未读到，请到运行记录核对）'

    def cited(text: str, ref_ids, *, own_only: bool = False) -> str:
        inline_marked = bool(_INLINE_SOURCES.search(text))
        allowed = set(ref_ids or ()) if own_only else None
        # 先处理原有的同形字面标记，再把已核对的【出处：R1】换成本报告的编号。
        text = _INLINE_SOURCES.sub(lambda m: inline(m, allowed), _defuse(text))
        text = _clean(text)
        if not inline_marked and not own_only:
            tags = book.tags(number(r) for r in ref_ids or [])
            text = (text + ' ' + tags).strip() if tags else text
        return text

    lines: list[str] = []
    if view.get('state') != 'done' and view.get('state_label'):
        lines.append(f"**结果状态**：{plain(view['state_label'])}")
    conclusion = view.get('conclusion')
    if isinstance(conclusion, dict):
        lines.append(f"**{conclusion.get('label') or '结论'}**：{plain(conclusion.get('display') or conclusion.get('value'))}")
    rows = view.get('table_rows')
    if isinstance(rows, list):
        # 逐行结果（与主线结果页同一口径）：每行的值、待人工核对说明与出处。
        lines.extend(_row_lines(view, rows, cited, lambda ids: book.tags(number(r) for r in ids or [])))
    for field in [] if isinstance(rows, list) else view.get('fields') or []:
        value = field.get('value')
        value = '、'.join(str(v) for v in value) if isinstance(value, list) else str(value or '')
        text = cited(value, field.get('sources')) or '—'
        lines.append(f"**{field.get('label')}**：{text}" + ('（待核）' if field.get('unverified') else ''))
    heading = '#' * level
    for section in [*(view.get('sections') or []), *(view.get('supplementary_sections') or [])]:
        if section.get('key') == '__consulted_sources':
            continue
        lines.append('')
        lines.append(f"{heading} {section.get('title') or '正文'}")
        text = cited(str(section.get('text') or ''), section.get('sources'))
        lines.append(text or '本节没有内容。')
    notes = [plain(a.get('text')) for a in view.get('attention') or [] if isinstance(a, dict)]
    notes = [n for n in dict.fromkeys(notes) if n]
    if notes:
        lines.append('')
        lines.append('提示：' + ''.join(n if n.endswith(('。', '！', '？')) else n + '。' for n in notes))
    return lines


def _row_lines(view: dict, rows: list, cited, tags) -> list[str]:
    if not rows:
        return ['没有整理出逐行结果。']
    fields = [(f.get('key'), f.get('label') or '结果') for f in view.get('fields') or [] if isinstance(f, dict)]
    lines = []
    for index, row in enumerate(r for r in rows if isinstance(r, dict)):
        values = row.get('values') if isinstance(row.get('values'), dict) else {}
        pending = row.get('state') != 'done'
        cells = []
        for key, label in fields:
            value = values.get(key)
            value = '、'.join(str(v) for v in value) if isinstance(value, list) else '' if value is None else str(value)
            cells.append(f"{label}：{cited(value, row.get('sources'), own_only=True) or '—'}")
        tag_text = tags(row.get('sources'))
        lines.append(f'{index + 1}. ' + '；'.join(cells) + ('（待人工核对）' if pending else '')
                     + (f' {tag_text}' if tag_text else ''))
        notes = [plain(n) for n in [row.get('coverage_note'), *(row.get('citation_notes') or [])]]
        notes = [n.rstrip('。') for n in dict.fromkeys(notes) if n]
        if notes:
            lines.append('   说明：' + '；'.join(notes) + '。')
        if not tag_text:
            lines.append('   出处：本行没有可展开的原文，请对照原文核对。')
    return lines


# ---- 逐项检查：运行保存的逐项台账 ----

def _check_lines(conn, run: dict, report: dict, book: SourceBook, *, level: int, user_id: str, role: str) -> list[str]:
    from app.services import check_result_completion as completion
    from app.services.check_items_batch_report import (_display_prose, _evidence_labels, _item_status,
                                                       _manual_reason)
    from app.services.reference_lookup import reader_item, reference_viewer
    from app.services.result_display import display_for
    from app.services.runtime_limits import item_failure_codes, pending_reason

    encounter_id = (report.get('encounter_ref') or {}).get('encounter_id')
    layered = report.get('evidence_policy') == 'layered_evidence/v1'
    display = display_for(report)
    labels = {**STATUS_LABELS, **(display.get('labels') or {})}
    state = completion.for_saved_run(run) or {}
    reasons = _reasons()
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        items = [reader_item(item) for item in report.get('items') or [] if isinstance(item, dict)]
    items = _named_basis(conn, items, user_id=user_id, role=role)
    grouped: dict[str, list[dict]] = {}
    for item in items:
        grouped.setdefault(_item_status(item, layered) or 'not_checked', []).append(item)
    counts = {status: len(group) for status, group in grouped.items()}

    issues, manual = counts.get('issue', 0), counts.get('manual_required', 0)
    unfinished = counts.get('not_checked', 0)
    if issues:
        headline = f'发现 {issues} 个问题' + (f'，另有 {manual} 项需人工确认' if manual else '')
    elif state.get('state') == 'incomplete' or unfinished:
        headline = '检查未完成' + (f'，已有 {manual} 项需人工确认' if manual else '')
    elif manual:
        headline = f'未发现问题，{manual} 项需人工确认'
    elif items and all(s in ('not_applicable', 'out_of_scope') for s in grouped):
        headline = '本次检查均不涉及'
    elif items:
        headline = '已检查项中未见问题' if state.get('can_claim_clear') is False else '未发现问题'
    else:
        headline = '未找到符合条件的检查对象'
    lines = [f'**检查结果**：{headline}']
    tally = '，'.join(f'{labels[s]} {counts[s]} 项' for s, _ in STATUS_TITLES if counts.get(s))
    if tally:
        lines.append(f'共检查 {len(items)} 项：{tally}。')
    for note in [state.get('scope_note'), *(state.get('stop_reasons') or [])]:
        if note and plain(note):
            lines.append(plain(note))
    listed = {f"{i.get('object_name') or ''} · {i.get('check_label') or ''}" for i in items}
    for pending in [*(state.get('pending') or []), *(state.get('manual') or [])]:
        if pending.get('label') not in listed and plain(pending.get('reason')):
            lines.append(plain(pending['reason']))

    heading = '#' * level
    for status, title in STATUS_TITLES:
        if status in display.get('counts', ()) or not grouped.get(status):
            continue
        lines.append('')
        lines.append(f'{heading} {title}')
        for index, item in enumerate(grouped[status], 1):
            name = ' · '.join(plain(v) for v in (item.get('object_name'), item.get('check_label')) if plain(v)) or '检查项'
            label = plain(item.get('conclusion')) if status in ('issue', 'no_concern') else labels[status]
            lines.append(f'{index}. **{name}**（{label or labels[status]}）')
            tags = []
            for basis in item.get('basis') or []:
                if not isinstance(basis, dict):
                    continue
                role_label = ROLE_LABELS.get(str(basis.get('role') or ''), '原文')
                lookup = basis.get('reference_lookup') if isinstance(basis.get('reference_lookup'), dict) else {}
                if basis.get('role') == 'reference_original' and (lookup.get('title') or basis.get('document_name')):
                    role_label = f"依据资料《{plain(lookup.get('title') or basis.get('document_name'))}》"
                tags.append(book.add(_source(basis, label=role_label, encounter_id=encounter_id)))
            if status == 'not_checked':
                reason = pending_reason(dict(conclusion_code='not_checked', gap_reasons=item_failure_codes(item)))
                lines.append(f'   原因：{plain(reason)}')
                continue
            evidence = _evidence_labels(item, False)
            reason = _display_prose(str(item.get('reason') or ''), evidence)
            if status == 'manual_required':
                reason = _manual_reason(item, reason)
            reason = plain(reason)
            tag_text = book.tags(tags)
            lines.append(f'   理由：{reason or "（未写明理由）"}' + (f' {tag_text}' if tag_text else ''))
            recommendation = plain(_display_prose(str(item.get('recommendation') or ''), evidence))
            if recommendation:
                lines.append(f'   建议：{recommendation}')
            hints = [plain(item.get('policy_notice'))]
            hints += [reasons.get(w.get('code'), '') for w in item.get('evidence_warnings') or [] if isinstance(w, dict)]
            hints += [plain(w.get('notice')) for w in item.get('preparation_warnings') or [] if isinstance(w, dict)]
            hints += [f"{entry['label']}：请到资料库打开核对" for entry in (
                (b.get('reference_lookup') or {}).get('review_entry') for b in item.get('basis') or []
                if isinstance(b, dict) and not b.get('quote')) if isinstance(entry, dict) and entry.get('label')]
            hints = [h.rstrip('。') for h in dict.fromkeys(hints) if h]
            if hints:
                lines.append('   提示：' + '；'.join(hints) + '。')
            if not tag_text:
                lines.append('   出处：本项没有可展开的原文，请对照病历核对。')
    return lines


def _named_basis(conn, items: list[dict], *, user_id: str, role: str) -> list[dict]:
    """给病历原文补上文书名称与日期，沿用主线结果页的同一套读取与权限。"""
    from app.services.skill_result_view_service import with_record_source_labels

    refs = {f'{i}:{j}': basis for i, item in enumerate(items)
            for j, basis in enumerate(item.get('basis') or []) if isinstance(basis, dict)}
    if not refs:
        return items
    try:
        named = with_record_source_labels(conn, {'refs': refs}, user_id=user_id, role=role)['refs']
    except Exception:
        return items
    result = []
    for i, item in enumerate(items):
        basis = [named.get(f'{i}:{j}', b) if isinstance(b, dict) else b for j, b in enumerate(item.get('basis') or [])]
        result.append({**item, 'basis': basis} if item.get('basis') else item)
    return result


# ---- 单个运行 ----

def _declared_shape(run: dict) -> bool:
    """版本快照里声明了作者输出格式（运行没保存作者结果时也算声明）。"""
    from app.services.hospital_report_helpers import version_shape
    try:
        return version_shape(loads_json(run.get('skill_version_snapshot_json'), {}) or {}) is not None
    except Exception:  # 快照格式读不懂按声明处理：宁可标无法核对，也不把运行原文当成功正文
        return True


def _check_items_verified(run: dict, report: dict) -> bool:
    """与主线运行详情同一道校验：提交回执、原输入与回执一致、台账契约。"""
    from app.services.check_items_contract import validate_saved
    from app.services.common_result_exit_service import verify_submission

    result = dict(output=run.get('output'), output_object=report,
                  trace=loads_json(run.get('trace_json'), {}) or {})
    try:
        if not verify_submission(result, run_id=run['run_id'], version_id=run.get('skill_version_id'),
                                 original_input=loads_json(run.get('inputs_json'), {}), check_input=True):
            return False
        validate_saved(report)
    except Exception:
        return False
    return True


def render_run(conn, run_id: str, book: SourceBook, *, user_id: str | None = None, role: str | None = None,
               level: int = 2, fallback_text: str = '') -> dict:
    """一次运行的报告段落：{'lines', 'identity', 'ok'}。读不到或核对不过时 ok=False 并给中文原因。

    流式回放、单项报告与患者综合报告都走这里，都按当前读者读主线校验后的结果。
    """
    run = fetch_one(conn, '''SELECT run_id, user_id, status, output, output_object_json, author_result_json,
        trace_json, agent_trace_json, skill_version_snapshot_json, skill_version_id, inputs_json
        FROM general_runs WHERE run_id=%s''', (run_id,))
    if not run:
        return dict(lines=[UNREADABLE], identity='', ok=False)
    user_id = user_id or str(run.get('user_id') or '')
    report = loads_json(run.get('output_object_json'), {}) or {}
    report = report if isinstance(report, dict) else {}
    author = loads_json(run.get('author_result_json'), None)
    identity = _record_label(conn, report)
    encounter_id = (report.get('encounter_ref') or {}).get('encounter_id')
    check_items = report.get('schema_version') == 'check_items/v1'
    authored = isinstance(author, dict) and bool(author.get('shape'))
    try:
        # 带逐项台账的运行先过主线详情同一道校验（不过时主线详情返回 409），不过就整项标无法核对，
        # 不再看作者正文或运行原文。
        if check_items and not _check_items_verified(run, report):
            return dict(lines=[UNVERIFIED], identity=identity, ok=False)
        if authored or check_items:
            role = role or _user_role(conn, user_id)
        if authored:
            from app.services.skill_result_view_service import run_view
            from app.services.patient_record_access import writing_excerpt_reader
            view = run_view(conn, run_id, user_id=user_id, role=role)
            if view.get('source') == 'author' and view.get('organized') is not False:
                return dict(lines=_author_lines(view, book, level=level, encounter_id=encounter_id,
                                                read_excerpt=writing_excerpt_reader(conn, user_id)),
                            identity=identity, ok=True)
            if not check_items:
                return dict(lines=[UNFORMATTED], identity=identity, ok=False)
        if check_items:
            return dict(lines=_check_lines(conn, run, report, book, level=level, user_id=user_id, role=role),
                        identity=identity, ok=True)
        if _declared_shape(run):
            # 声明了作者格式却没有有效作者结果：运行原文不是可核对的正文。
            return dict(lines=[UNFORMATTED], identity=identity, ok=False)
    except Exception:
        logger.exception('院内报告读取运行结果失败 run=%s', run_id)
        return dict(lines=[UNREADABLE], identity=identity, ok=False)
    text = plain(run.get('output') or fallback_text)
    if not text:
        return dict(lines=['本项没有输出内容。'], identity=identity, ok=False)
    return dict(lines=[text, '', NO_SOURCES], identity=identity, ok=True)


def run_report(conn, run_id: str, *, user_id: str | None = None, role: str | None = None,
               fallback_text: str = '') -> tuple[str, dict]:
    """单项报告正文与引用来源。"""
    book = SourceBook()
    part = render_run(conn, run_id, book, user_id=user_id, role=role, level=2, fallback_text=fallback_text)
    lines = ([part['identity'], ''] if part['identity'] else []) + part['lines']
    tail = book.appendix()
    text = '\n'.join([*lines, *([''] + tail if tail else [])]).strip()
    return text, book.sources_json()


# ---- 患者综合报告 ----

class NoReadableResult(Exception):
    """单项都显示已完成，但没有一项能按当前读者读回并通过核对。"""


def patient_summary(conn, job: dict, patient: dict) -> tuple[str, dict] | None:
    """按技能分节拼接一个病人的全部单项结果。

    一项都没完成时返回 None；有已完成单项却一项都读不回时抛 NoReadableResult，不出报告。
    """
    items = fetch_all(conn, """SELECT agent_name, status, error_msg, result_id FROM batch_job_items
        WHERE job_id=%s AND patient_id=%s ORDER BY idx, id""", (job['id'], patient['patient_id']))
    if not any(item['status'] == '已完成' and item.get('result_id') for item in items):
        return None
    user_id = str(job.get('created_by') or '')
    role = _user_role(conn, user_id)
    book = SourceBook()
    sections, identity, done = [], '', 0
    for index, item in enumerate(items, 1):
        name = plain(item.get('agent_name')) or '智能体'
        sections.append('')
        sections.append(f'## {index}. {name}')
        if item['status'] != '已完成' or not item.get('result_id'):
            sections.append('本项未完成：' + failure_reason(item.get('error_msg') or item['status']))
            continue
        part = render_run(conn, item['result_id'], book, user_id=user_id, role=role, level=3)
        identity = identity or part['identity']
        done += part['ok']
        sections.extend(part['lines'])
    if not done:
        raise NoReadableResult()
    head = ['# 患者综合报告']
    if identity:
        head.append(identity)
    head += ['', f'本报告按智能体逐项拼接各自已核对的结果，未经改写。共 {len(items)} 个智能体，'
                 f'{done} 个有结果，{len(items) - done} 个未完成或无法读取。方括号编号可展开查看原文。']
    tail = book.appendix()
    text = '\n'.join([*head, *sections, *([''] + tail if tail else [])]).strip()
    return text, book.sources_json()
