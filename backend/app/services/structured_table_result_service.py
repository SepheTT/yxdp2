"""Host qualification of generic structured rows; uses the shared passage matcher."""
import hashlib
import json
from copy import deepcopy

from app.services.evidence_floor_service import delivered_sources, REASONS
from app.services.table_finding_evidence import _quote_supported


TABLE_BASIS_PROMPT = (
    "## 表格结果合同（宿主要求）\n"
    "执行顺序：读一节→立即用append_table_rows提交这一节整理出的行→再读下一节。"
    "每批建议1至10行（长原文减少行数），一节超过一批时先分批提交完再续读。已提交的行会被平台保存；"
    "不要等读完整本再输出整张表。提交后的原文历史会压缩为定位回执，不能据回执猜测原文；需复用原文时重新读取。columns固定，start_row为宿主已保存行数（从0开始）；"
    '最后只输出{"complete":true}，不得重发已保存的行。宿主累积并导出Excel。\n'
    '每批参数：{"start_row":0,"columns":["药品","内容"],"rows":[{"cells":{"药品":"名称","内容":"整理内容"},'
    '"basis":[{"source_ref":"复制工具实际返回的source_ref","quote":"逐字复制该条content中的原文","page_no":1}]}]}。\n'
    "每行的basis与cells并列，不能放进单元格。basis必须是数组，每条至少含source_ref和quote；"
    "source_ref原样复制search_skill_kb/read_skill_kb_section实际返回编号，quote逐字取自同一编号已交付原文。"
    "只写《文件》第N页不能替代basis；无原文依据的行仍需人工。禁止编造引用、页码、剂量或未交付的后文。\n"
    "全书整理必须从document_name + page_no=1开始，按continuation续读到空；检索定位不代表读完整本。"
    "reading_progress只说明已交付范围，不证明条目提取穷尽；预算不足明确标注未读范围。"
)


def _validate_shape(value):
    if not isinstance(value, dict):
        raise ValueError('structured_table_invalid')
    columns, rows = value.get('columns'), value.get('rows')
    if (not isinstance(columns, list) or not columns or len(columns) > 100
            or any(not isinstance(c, str) or not c.strip() or len(c) > 120 for c in columns)
            or len(set(columns)) != len(columns) or not isinstance(rows, list) or len(rows) > 10000):
        raise ValueError('structured_table_invalid')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('cells'), dict) or set(row['cells']) != set(columns):
            raise ValueError('structured_table_row_invalid')
        if any(not isinstance(v, (str, int, float, type(None))) or isinstance(v, bool) for v in row['cells'].values()):
            raise ValueError('structured_table_cell_invalid')
    return columns, rows


def _recover_rows(output):
    """Decode only whole JSON row objects from a broken top-level rows array.

    Never repair a string, invent a delimiter, or publish a fragment of a row.
    """
    decoder = json.JSONDecoder()
    text = str(output or '').strip()
    value, pos = {}, 1
    if not text.startswith('{'):
        return value
    try:
        while pos < len(text):
            while text[pos:pos+1] and text[pos] in ' \t\r\n,':
                pos += 1
            key, pos = decoder.raw_decode(text, pos)
            while text[pos:pos+1] and text[pos].isspace():
                pos += 1
            if text[pos:pos+1] != ':' or not isinstance(key, str) or key in value:
                break
            pos += 1
            while text[pos:pos+1] and text[pos].isspace():
                pos += 1
            if key == 'rows' and text[pos:pos+1] == '[':
                rows = value['rows'] = []
                pos += 1
                while len(rows) < 10000:
                    while text[pos:pos+1] and text[pos].isspace():
                        pos += 1
                    row, pos = decoder.raw_decode(text, pos)
                    rows.append(row)
                    while text[pos:pos+1] and text[pos].isspace():
                        pos += 1
                    if text[pos:pos+1] != ',':
                        return value
                    pos += 1
                return value
            value[key], pos = decoder.raw_decode(text, pos)
            while text[pos:pos+1] and text[pos].isspace():
                pos += 1
            if text[pos:pos+1] != ',':
                break
            pos += 1
    except (ValueError, IndexError):
        pass
    return value


def qualify_table_submission(output, *, registry=None, sources=None, run_id='', reason=None,
                             reading_progress=()):
    """Recover whole rows; output-format failures are reviewable partial results."""
    try:
        value = json.loads(output) if isinstance(output, str) else deepcopy(output)
    except (TypeError, ValueError):
        value = _recover_rows(output)
        reason = reason or 'invalid_json'
    try:
        columns, _ = _validate_shape(dict(columns=value.get('columns'), rows=[]))
    except (ValueError, AttributeError):
        value = dict(columns=['整理内容'], rows=[])
        columns = value['columns']
        reason = reason or 'invalid_table'
    rows = value.get('rows')
    if not isinstance(rows, list):
        rows = []
        reason = reason or 'invalid_table'
    valid = []
    for row in rows[:10000]:
        try:
            _validate_shape(dict(columns=columns, rows=[row]))
            valid.append(row)
        except ValueError:
            reason = reason or 'invalid_row'
    if len(rows) > 10000:
        reason = reason or 'row_limit'
    table, floor = qualify_table(dict(columns=columns, rows=valid), registry=registry,
        sources=sources, run_id=run_id)
    return mark_completion(table, floor, reason=reason, reading_progress=reading_progress)


def mark_completion(table, floor, *, reason=None, reading_progress=()):
    if any(not p.get('complete') for p in reading_progress):
        reason = reason or 'unread_source'
    if not table['rows']:
        reason = reason or 'no_rows'
    pages = [b['page_no'] for row in table['rows'] for b in row['basis']
             if isinstance(b.get('page_no'), int)]
    page = max(pages, default=None)
    labels = {'output_truncated': '输出被截断', 'invalid_json': '输出JSON不合法',
              'invalid_table': '表格格式不合法', 'invalid_row': '部分行格式不合法',
              'row_limit': '行数上限耗尽', 'unread_source': '资料未读完',
              'no_rows': '未交付可解析行', 'protocol_error': '输出工具参数不合法'}
    notice = (f"未完成：{labels.get(reason, '预算耗尽（' + str(reason) + '）')}，"
              f"已整理到第{len(table['rows'])}行" + (f"，最后已核对依据在第{page}页" if page is not None else '')
              + '；需人工继续整理。') if reason else ''
    table['completion'] = dict(status=('partial' if table['rows'] else 'not_completed') if reason else 'complete',
        reason=reason, row_count=len(table['rows']), last_basis_page_no=page, notice=notice)
    if reading_progress:
        table['reading_progress'] = list(reading_progress)
    floor['needs_manual'] |= bool(reason)
    floor['completion'] = deepcopy(table['completion'])
    return table, floor


class TableRowAccumulator:
    """Run-local result storage, with row evidence checked when submitted."""
    def __init__(self, *, registry=None, run_id=''):
        self.registry, self.run_id = registry, run_id
        self.table = None
        self.pending_rejection = False
        self.submitted_refs = set()
        self.sent_hashes = set()
        self.active_read_refs = set()
        self.reads_since_submit = 0
        self.reminder = None
        self.floor = dict(schema_version='evidence_floor/v1', findings=[], needs_manual=False)

    @staticmethod
    def _digest(content):
        return hashlib.sha256(str(content or '').encode()).hexdigest()

    def bind_budget(self, budget, steps):
        # Same actual-request observer and history-compactor lifecycle as
        # RecordSkillInput (#735/#741). Full receipts stay host-owned.
        self.loop_budget, self.steps = budget, steps
        budget.input_observer = self.input_sent
        budget.message_compactor = self.compact_history

    def input_sent(self, messages):
        self.sent_hashes.update(self._digest(m.get('content')) for m in messages
                                if m.get('role') == 'tool')

    def returned(self, name, payload):
        if not payload.get('ok'):
            return
        if name in ('read_skill_kb_section', 'search_skill_kb') and payload.get('results'):
            self.reads_since_submit += 1
            self.active_read_refs = {r.get('source_ref') for r in payload['results'] if isinstance(r, dict)}
        elif name == 'append_table_rows':
            self.reads_since_submit = 0

    def compact_history(self, messages, tools, kwargs, force=False):
        from app.services.material_blocks.run_budget import estimate_tokens
        from app.services.tool_runtime.kb_delivery import delivered_text
        before = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs))
        count = 0
        for message in messages:
            if (message.get('role') != 'tool'
                    or self._digest(message.get('content')) not in self.sent_hashes):
                continue
            try:
                payload = json.loads(message.get('content') or '')
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
                continue
            changed = False
            for hit in payload['results']:
                if not isinstance(hit, dict) or hit.get('source_ref') not in self.submitted_refs:
                    continue
                # Keep the latest read available for multiple submission batches.
                # Advancing to another read closes that working section.
                if not force and hit['source_ref'] in self.active_read_refs:
                    continue
                text = delivered_text(hit)
                if not text:
                    continue
                hit['previously_delivered_original'] = dict(source_ref=hit['source_ref'],
                    page_no=hit.get('page_no'), chars=len(text),
                    text_hash=hashlib.sha256(text.encode()).hexdigest(),
                    notice='原文此前已实际交付并提交整理行，宿主保留完整依据；此处仅为回执，需原文时重新读取。')
                for key in ('content', 'quote_text', 'text', 'excerpt', 'snippet', 'parent_context'):
                    hit.pop(key, None)
                changed = True
            if changed:
                message['content'] = json.dumps(payload, ensure_ascii=False)
                self.sent_hashes.add(self._digest(message['content']))
                count += 1
        if count:
            self.steps.append(dict(tool='table_context_compaction', messages=count,
                input_tokens_before=before,
                input_tokens_after=estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)),
                evidence_policy='actually_sent_and_submitted_only; host_originals_unchanged'))
        # One current reminder, updated in place, after complete tool pairs.
        pressure = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)) >= self.loop_budget.max_input * .65
        returned_ids = {m.get('tool_call_id') for m in messages if m.get('role') == 'tool'}
        pending_tools = any(call.get('id') not in returned_ids for m in messages
                            for call in m.get('tool_calls', []))
        if pending_tools:
            return
        remind = bool(tools and self.reads_since_submit and (self.reads_since_submit >= 2 or pressure))
        if remind:
            if self.reminder is None:
                self.reminder = dict(role='system', content='')
                messages.append(self.reminder)
            count = len(self.table['rows']) if self.table else 0
            self.reminder['content'] = (
                f'[宿主表格提交提醒] 已连续读取{self.reads_since_submit}次，已保存{count}行。'
                + ('输入预算已达到65%，' if pressure else '')
                + '请先用append_table_rows提交已读资料中整理出的行，再读下一节；'
                '已提交的行会被平台保存。每行仍须实际交付的source_ref与逐字原文，'
                '没有相关条目可继续读取，禁止为了提交而编造行。')
        elif self.reminder is not None:
            messages[:] = [m for m in messages if m is not self.reminder]
            self.reminder = None

    def append(self, args):
        try:
            columns, rows = _validate_shape(args)
            count = len(self.table['rows']) if self.table else 0
            start = args.get('start_row')
            if type(start) is not int or start != count:
                raise ValueError('start_row_mismatch')
            if not rows or len(rows) > 100 or count + len(rows) > 10000:
                raise ValueError('batch_row_limit')
            if self.table and columns != self.table['columns']:
                raise ValueError('columns_mismatch')
            table, floor = qualify_table(args, registry=self.registry, run_id=self.run_id)
        except (ValueError, TypeError, AttributeError) as exc:
            self.pending_rejection = True
            return dict(ok=False, error=str(exc), saved_rows=len(self.table['rows']) if self.table else 0)
        self.pending_rejection = False
        if self.table is None:
            self.table = dict(columns=columns, rows=[])
        self.table['rows'].extend(table['rows'])
        self.submitted_refs.update(b['source_ref'] for row in table['rows'] for b in row['basis'])
        for finding in floor['findings']:
            finding['conclusion'] = f"第{len(self.floor['findings'])+1}行"
            self.floor['findings'].append(finding)
        self.floor['needs_manual'] |= floor['needs_manual']
        return dict(ok=True, saved_rows=len(self.table['rows']), needs_manual=floor['needs_manual'])

    def finish(self, output, *, reason=None, reading_progress=()):
        if self.pending_rejection:
            reason = reason or 'invalid_row'
        if self.table is None:
            return qualify_table_submission(output, registry=self.registry, run_id=self.run_id,
                reason=reason, reading_progress=reading_progress)
        try:
            ack = json.loads(output)
        except (ValueError, TypeError):
            ack = None
        if not isinstance(ack, dict) or set(ack) != {'complete'} or ack['complete'] is not True:
            reason = reason or 'invalid_json'
        return mark_completion(deepcopy(self.table), deepcopy(self.floor), reason=reason,
            reading_progress=reading_progress)


def table_contract(version):
    raw = (version or {}).get('output_schema_json') or (version or {}).get('output_schema') or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    contract = raw.get('result_contract') or {}
    return contract.get('kind') == 'json' and contract.get('export_formats') == ['xlsx']


def qualify_table(output, *, registry=None, sources=None, run_id=''):
    value = json.loads(output) if isinstance(output, str) else deepcopy(output)
    columns, rows = _validate_shape(value)
    served = delivered_sources(registry) if sources is None else sources
    by_ref = {s['source_ref']: s for s in served}
    safe_rows, findings = [], []
    for row in rows:
        accepted, rejected = [], []
        claims = row.get('basis')
        for claim in claims if isinstance(claims, list) else []:
            source = by_ref.get(str(claim.get('source_ref') or '')) if isinstance(claim, dict) else None
            quote = claim.get('quote') if isinstance(claim, dict) else None
            if (not source or not isinstance(quote, str) or not quote.strip()
                    or not _quote_supported(quote, source['excerpt'])
                    or ('page_no' in claim and claim['page_no'] != source['page_no'])
                    or any(claim[k] != source.get(k) for k in ('document_id', 'document_name') if k in claim)):
                rejected.append({'reason': 'citation_rejected'})
            else:
                accepted.append(dict(kind='kb', source_ref=source['source_ref'], document_id=source['document_id'],
                    document_name=source['document_name'], page_no=source['page_no'], quote=quote))
        # Locators in individual cells are also claims; a valid row ref cannot
        # excuse a fabricated page embedded in one of its requested columns.
        from app.services.table_finding_evidence import child_basis
        _, cell_rejected = child_basis('\n'.join(str(v or '') for v in row['cells'].values()), served, run_id)
        rejected.extend(cell_rejected)
        gaps = (['citation_rejected'] if rejected else []) + ([] if accepted else ['basis_missing'])
        finding = dict(conclusion=f'第{len(safe_rows)+1}行', reason='资料整理行', verdict='需人工' if gaps else '已核对依据',
            require='source_text', basis=accepted, gap_reasons=gaps, review_reasons=[REASONS[g] for g in gaps], rejected_citations=rejected)
        findings.append(finding)
        safe_rows.append(dict(cells=deepcopy(row['cells']), basis=accepted, status=finding['verdict'], review_reasons=finding['review_reasons']))
    table = dict(columns=columns, rows=safe_rows)
    return table, dict(schema_version='evidence_floor/v1', findings=findings, needs_manual=any(f['gap_reasons'] for f in findings))
