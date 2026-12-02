"""Host qualification of generic structured rows; uses the shared passage matcher."""
import hashlib
import json
import re
from copy import deepcopy

from app.services.evidence_floor_service import delivered_sources, REASONS
from app.services.table_finding_evidence import delivered_quote_basis
from app.services.table_submission_codec import expand_submission, original_ref


TABLE_BASIS_PROMPT = (
    "## 表格结果合同（宿主要求）\n"
    "执行顺序：读一节→立即用append_table_rows提交这一节整理出的行→再读下一节。"
    "每批建议1至10行（长原文减少行数），一节超过一批时先分批提交完再续读。已提交的行会被平台保存；"
    "不要等读完整本再输出整张表。提交后的原文历史会压缩为定位回执，不能据回执猜测原文；需复用原文时重新读取。固定columns可省略（无合同首次须提供），start_row为宿主已保存行数（从0开始）；"
    "连续读取两次后宿主暂停续读，必须先提交新行；若本节确无条目，保持columns和start_row=已保存行数，"
    "提交rows=[]及no_entries_reason（一句话说明本节为何无条目，1至1000字），确认后可续读，不得编造行。"
    '最后只输出{"complete":true}，不得重发已保存的行。宿主累积并导出Excel。\n'
    '每批参数：{"start_row":0,"columns":["药品","内容"],"rows":[{"cells":{"药品":"名称","内容":"整理内容"},'
    '"basis":[{"source_ref":"复制工具实际返回的source_ref","quote":"逐字复制该条content中的原文","page_no":1}]}]}。\n'
    "每行的basis与cells并列，不能放进单元格。basis必须是数组，每条至少含source_ref和quote；"
    "source_ref原样复制search_skill_kb/read_skill_kb_section实际返回编号，quote逐字取自同一编号已交付原文。"
    "同次读取、同页连续单元的逐字原文可合并，source_ref使用原文起始单元编号，不能跳过中间原文。"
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
                             reading_progress=(), read_windows=()):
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
        sources=sources, run_id=run_id, read_windows=read_windows)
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
              'no_rows': '未交付可解析行', 'protocol_error': '输出工具参数不合法',
              'tool_call_repeated': '工具调用重复', 'execution_interrupted': '执行中断'}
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


# Share of one request's input ceiling at which reads pause and history is compacted.
INPUT_PRESSURE = .65
CUMULATIVE_NOTICE_TIERS = (.65, .80)


class SubmissionProgress:
    """Count accepted changes, not model calls or repeated acknowledgements."""
    def __init__(self):
        self.previous = None
        self.idle_rounds = 0

    def stalled(self, accumulator):
        current = accumulator.submission_progress()
        self.idle_rounds = self.idle_rounds + 1 if current == self.previous else 0
        self.previous = current
        return self.idle_rounds >= 2


class TableRowAccumulator:
    """Run-local result storage, with row evidence checked when submitted."""
    def __init__(self, *, registry=None, run_id='', item_contract=None):
        self.registry, self.run_id = registry, run_id
        self.expected_columns = None
        self.section_item = None
        self.section_no_entries = None
        self.section_checked = None
        self.section_sent_refs = set()
        self.section_deliveries = []
        self.item_contract = deepcopy(item_contract)
        self.item_snapshot = None
        self.allow_cell_refs = True  # Table delivery narrows this to the bound object's available locators.
        self.item_rows, self.item_findings, self.item_digests = {}, {}, {}
        self.item_rejections = []
        self.rejected_item_batches = set()
        self.reference_tools_called = set()
        self.reference_tools_hit = set()
        self.reference_tools_unverified = {}
        self.item_correction_pending = {}
        # Bound by the runtime for item ledgers: one fresh-context consistency review.
        self.reviewer, self.review_rules, self.reviewed = None, '', False
        self.warnings = []
        # Each (object, check, gap) can be offered once, including gaps found later.
        self.item_correction_offered = set()
        self.item_correction_counts = {}
        self.item_revalidate = None
        self.table = None
        self.pending_rejection = False
        self.saved_batches = {}
        self.submitted_refs = set()
        self.sent_hashes = set()
        self.active_read_refs = set()
        self.reads_since_submit = 0
        self.read_windows = []
        self.reminder = None
        self.floor = dict(schema_version='evidence_floor/v1', findings=[], needs_manual=False)

    @staticmethod
    def _digest(content):
        return hashlib.sha256(str(content or '').encode()).hexdigest()

    def bind_budget(self, budget, steps):
        # Same actual-request observer and history-compactor lifecycle as
        # RecordSkillInput (#735/#741). Full receipts stay host-owned.
        self.loop_budget, self.steps = budget, steps
        budget.bind_delivery(self)
        if self.item_contract is not None and self.item_contract['object_collection'] == 'table_objects':
            # The table compactor retains an original for unsubmitted checks.
            # The generic document compactor would subsequently erase it again.
            budget.message_compactor = self.compact_history

    def input_sent(self, messages):
        if self.section_item is not None:
            for m in messages:
                if m.get('role')!='tool': continue
                try: payload=json.loads(m.get('content') or '{}')
                except ValueError: continue
                if isinstance(payload,dict):
                    by_ref={s['source_ref']:s for s in delivered_sources(self.registry)}
                    for hit in payload.get('results',[]):
                        if not isinstance(hit,dict) or not hit.get('content'): continue
                        source=by_ref.get(hit.get('source_ref'))
                        if source:
                            delivery={**source,'excerpt':hit['content'],
                                'delivery_window':[hit.get('delivered_start',0),hit.get('delivered_end',len(hit['content']))]}
                            delivery.pop('delivered_windows',None)
                            if delivery not in self.section_deliveries: self.section_deliveries.append(delivery)
                            self.section_sent_refs.add(hit['source_ref'])
        self.sent_hashes.update(self._digest(m.get('content')) for m in messages
                                if m.get('role') == 'tool')

    def returned(self, name, payload, args=None):
        from app.services.tool_runtime.reference_data_tools import (
            REFERENCE_DATA_TOOLS, DRUG_INTERACTION_TOOL, REFERENCE_PACKAGE_UNAVAILABLE)
        if self.item_contract is not None and name in REFERENCE_DATA_TOOLS:
            self.reference_tools_called.add(name)
            unverified = self.reference_tools_unverified.setdefault(name, [])
            # A reference library only adds evidence. Only an unusable library blocks a
            # no-concern item; a drug the library does not cover is left to the skill rules.
            if name == DRUG_INTERACTION_TOOL:
                unverified.extend({k: deepcopy(pair.get(k)) for k in ('a', 'b', 'status', 'note')}
                    for pair in payload.get('results', []) if pair.get('status') == 'db_unavailable')
                if any(pair.get('status') == 'hit' for pair in payload.get('results', [])):
                    self.reference_tools_hit.add(name)
            codes = [c for c in payload.get('reason_codes') or [] if c in REFERENCE_PACKAGE_UNAVAILABLE]
            if codes:
                unverified.append(dict(reason_codes=codes,
                    **(dict(name=(args or {}).get('name')) if name != DRUG_INTERACTION_TOOL else {})))
        if self.item_contract is not None and self.item_contract['object_collection'] == 'table_objects':
            self.item_input.delivery.returned(name, payload)
        if not payload.get('ok'):
            return
        if self.item_contract is not None and self.is_read(name) and not payload.get('results'):
            self.reads_since_submit += 1
        if self.is_read(name) and not name.startswith('patient_record_') and payload.get('results'):
            self.reads_since_submit += 1
            self.active_read_refs = {r.get('source_ref') for r in payload['results'] if isinstance(r, dict)}
            if name == 'read_skill_kb_section':
                # Copy the actual receipt before prompt compaction. An unknown
                # unit is an adjacency barrier, not permission to skip it.
                by_ref = {s['source_ref']: s for s in delivered_sources(self.registry)}
                window = []
                for hit in payload['results']:
                    source = by_ref.get(hit.get('source_ref')) if isinstance(hit, dict) else None
                    if (source and hit.get('page_no') == source['page_no']
                            and hit.get('doc_title') == source['document_name']
                            and isinstance(hit.get('content'), str) and hit['content']):
                        window.append({**source, 'excerpt': hit['content']})
                    else:
                        if window:
                            self.read_windows.append(window)
                        window = []
                if window:
                    self.read_windows.append(window)
        elif name == 'append_table_rows' and payload.get('read_batch_closed'):
            self.reads_since_submit = 0

    def before_read(self, name, args):
        if self.item_contract is not None and self.item_contract['object_collection'] == 'table_objects':
            # Finite checks need evidence before an immutable decision, so the
            # document cadence does not apply. Near the input budget, unsaved
            # checks would all be lost: reads pause until the model saves.
            if getattr(self, 'budget_pressure', False) and self.items_remaining() > 0:
                return dict(ok=False, error='table_submit_required', saved_rows=len(self.item_rows),
                    notice='输入额度已用到65%，读取暂停。先用append_table_rows保存依据已齐的项；依据不齐的项提交需人工并写明缺口。')
            return None
        if self.section_item is not None:
            # A frozen section object is already bounded; the read gate only
            # protects open-ended whole-document and per-item loops (#760).
            if self.section_sent_refs and name == 'read_skill_kb_section' and not args.get('source_chunk_id') and not args.get('supplemental') and not args.get('continuation'):
                return dict(ok=False,error='section_already_delivered',notice='主范围已完整交付，请提交整理行；边界补读须supplemental=true或source_chunk_id。')
            return None
        if self.is_read(name) and self.reads_since_submit >= 2:
            return dict(ok=False, error='table_submit_required', reads_since_submit=self.reads_since_submit,
                saved_rows=len(self.table['rows']) if self.table else 0,
                notice='续读已暂停，原continuation仍有效。先用append_table_rows保存新行；'
                    '若已读范围没有相关条目，提交rows=[]与no_entries_reason说明原因，禁止编造行。')

    def _review_saved_items(self, pairs=None):
        """Once, when every pair is saved: contradicting conclusions go back for one correction."""
        if self.reviewer is None or self.reviewed or self.item_snapshot is None or self.items_remaining() > 0:
            return
        self.reviewed = True
        from app.services.check_items_contract import LABELS
        from app.services.consistency_review_service import checked, reason
        from app.services.runtime_limit_visibility import safe_review_quote_window as review_quote_window
        labels = {c['check_id']: c['label'] for c in self.item_contract.get('checks') or []}
        names = {f'item{i}': key for i, key in enumerate(self.item_rows)
                 if pairs is None or key in pairs}
        if not names:
            return
        conclusions = [dict(key=name, label=labels.get(key[1], key[1]),
            conclusion=LABELS[self.item_rows[key].get('proposed_conclusion_code', self.item_rows[key]['conclusion_code'])],
            reason=self.item_rows[key].get('reason'),
            **review_quote_window([b.get('quote') for b in self.item_rows[key].get('basis') or []],
                scope=dict(object_id=key[0], check_id=key[1])))
            for name, key in names.items()]
        findings, step = checked(self.reviewer, rules=self.review_rules, conclusions=conclusions,
                                 allowed=tuple(LABELS.values()), warnings=self.warnings)
        for name, finding in findings.items():
            key = names[name]
            item, record = self.item_rows[key], self.item_findings[key]
            item['consistency_review'] = finding
            if 'rule_inconsistent' not in item['gap_reasons']:
                item['gap_reasons'].append('rule_inconsistent')
            item['review_reasons'] = [*item.get('review_reasons', []), reason(finding)]
            item.setdefault('proposed_conclusion_code', item['conclusion_code'])
            item.setdefault('proposed_conclusion', item['conclusion'])
            item.update(conclusion_code='manual_required', evidence_floor_verdict='需人工')
            record.update(gap_reasons=list(item['gap_reasons']), review_reasons=list(item['review_reasons']), verdict='需人工')
            self._offer_item_correction(key, ['rule_inconsistent'])
        self.steps.append(step)

    def items_remaining(self):
        if self.item_snapshot is None:
            return 0
        return len(self.item_snapshot['object_ids']) * len(self.item_snapshot['check_ids']) - len(self.item_rows)

    def remaining_requirements(self):
        """What each unsaved check still needs, read from the contract: the stop signal per item."""
        if self.item_snapshot is None or self.item_contract is None:
            return ''
        saved = set(self.item_rows)
        role = {'object_original': '对象原文', 'reference_original': '资料原文', 'local_rule_original': '本院规则原文'}
        names = lambda roles: '+'.join(role.get(r, r) for r in roles)
        parts = []
        for check in self.item_contract.get('checks') or []:
            if all((o, check['check_id']) in saved for o in self.item_snapshot['object_ids']):
                continue
            no_concern = check.get('no_concern_basis_roles') or check['assessed_basis_roles']
            parts.append(f"{check['check_id']} {check['label']}（未见可疑需{names(no_concern)}；"
                         f"问题需{names(check['assessed_basis_roles'])}）")
        return ('未保存项及所需依据：' + '、'.join(parts) + '。已具备所需依据的项直接保存，不必再查。') if parts else ''

    def is_read(self, name):
        from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS
        return name in ('read_skill_kb_section', 'search_skill_kb', 'read_skill_rules', *REFERENCE_DATA_TOOLS) or (
            self.item_contract is not None and name.startswith('patient_record_'))

    def compact_history(self, messages, tools, kwargs, force=False):
        from app.services.material_blocks.run_budget import estimate_tokens
        from app.services.tool_runtime.kb_delivery import delivered_text
        before = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs))
        count = 0
        original_messages = messages
        compacted_hashes = set()
        # Build a candidate first; rewriting sent history can lose the cached prefix.
        if force or getattr(self, 'submission_closing', False) or before >= self.loop_budget.max_input * INPUT_PRESSURE:
            messages = deepcopy(messages)
            # Keep one original of each unsubmitted source available to the model.
            # A delivery receipt authorizes a quote; it cannot teach the quote text.
            latest = {}
            for index, message in enumerate(messages):
                if message.get('role') != 'tool':
                    continue
                try:
                    payload = json.loads(message.get('content') or '')
                except (TypeError, ValueError):
                    continue
                if isinstance(payload, dict):
                    for hit in payload.get('results', []):
                        if isinstance(hit, dict) and hit.get('source_ref') and delivered_text(hit):
                            latest[hit['source_ref']] = index
            # A read the model received before its latest save and never cited is
            # stale: it had its chance. It shrinks to a receipt that can be re-read.
            last_save = max((i for i, m in enumerate(messages) if m.get('role') == 'assistant' and any(
                (c.get('function') or {}).get('name') == 'append_table_rows' for c in m.get('tool_calls') or [])), default=-1)
            for index, message in enumerate(messages):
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
                stale = index < last_save and self.item_contract is not None
                for hit in payload['results']:
                    if (not isinstance(hit, dict) or not hit.get('source_ref') or
                            (original_ref(self.registry, hit['source_ref']) not in self.submitted_refs and not stale
                             and not getattr(self, 'submission_closing', False))):
                        continue
                    if (original_ref(self.registry, hit['source_ref']) not in self.submitted_refs and not stale
                            and latest.get(hit['source_ref']) == index):
                        continue
                    # Keep the latest read available for multiple submission batches.
                    # Advancing to another read closes that working section.
                    if not force and original_ref(self.registry, hit['source_ref']) in self.active_read_refs:
                        continue
                    text = delivered_text(hit)
                    if not text:
                        continue
                    reduced = deepcopy(hit)
                    reduced['previously_delivered_original'] = dict(source_ref=hit['source_ref'],
                        page_no=hit.get('page_no'), chars=len(text),
                        text_hash=hashlib.sha256(text.encode()).hexdigest(),
                        notice='原文此前已实际交付，宿主保留完整依据；此处仅为回执，不得据此猜测原文。'
                            + ('如需引用，用read_skill_kb_section按source_chunk_id重新读取。'
                               if original_ref(self.registry, hit['source_ref']) not in self.submitted_refs and hit.get('source_chunk_id') else ''))
                    for key in ('content', 'quote_text', 'text', 'excerpt', 'snippet', 'parent_context'):
                        reduced.pop(key, None)
                    if len(json.dumps(reduced, ensure_ascii=False)) >= len(json.dumps(hit, ensure_ascii=False)):
                        continue
                    hit.clear()
                    hit.update(reduced)
                    changed = True
                if changed:
                    message['content'] = json.dumps(payload, ensure_ascii=False)
                    compacted_hashes.add(self._digest(message['content']))
                    count += 1
        if count:
            after = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs))
            ratio = self.loop_budget.last_cache_hit_ratio
            previous = self.loop_budget.last_request
            if previous is not None:
                from app.services.tool_loop_budget import _request_shape
                shape = _request_shape(self.loop_budget.payload(original_messages, tools, kwargs))
                # A changed tool list or earlier history rewrite already forfeits
                # the prefix; this compaction has no further cache cost.
                old_shape = previous[0]
                if len(shape) < len(old_shape) or shape[:len(old_shape)] != old_shape:
                    ratio = 0
            # Without cache statistics require at least 30% savings. A measured
            # cache hit estimates the full prefix lost on the next request.
            profitable = before - after > before * (ratio if ratio is not None else 0.30)
            # Compaction is required regardless of cache cost when, without it,
            # this or the next round of the same growth would exceed the request
            # ceiling, or this request would hit the cumulative cap, and the
            # compacted request (computed in full) stays within both.
            budget = self.loop_budget
            growth = budget.admission_tokens(budget.payload(original_messages, tools, kwargs))
            cap = budget.max_total_input
            def stops(size, cost):
                return size > budget.max_input or (cap is not None and
                    budget.total_input + cost + budget._closing_reserve(size, cost) > cap)
            necessary = ((before + growth > budget.max_input or stops(before, growth))
                         and not stops(after, after))
            if profitable or necessary:
                for original, candidate in zip(original_messages, messages):
                    if original != candidate:
                        original['content'] = candidate['content']
                self.sent_hashes.update(compacted_hashes)
            else:
                count = 0
        messages = original_messages
        if count:
            self.steps.append(dict(tool='table_context_compaction', messages=count,
                input_tokens_before=before,
                input_tokens_after=estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)),
                evidence_policy=('actually_sent_only; host_originals_unchanged' if getattr(self, 'submission_closing', False)
                                 else 'actually_sent_and_submitted_only; host_originals_unchanged')))
        # Preserve sent history: changing reminders are appended after complete tool pairs.
        payload = self.loop_budget.payload(messages, tools, kwargs)
        size = estimate_tokens(payload)
        # Only request size pauses reads: compaction can relieve it. Cumulative
        # use never decreases, so it only reminds once per tier; the hard stop
        # stays with the cumulative cap and its closing reserve.
        pressure = size >= self.loop_budget.max_input * INPUT_PRESSURE
        cap = self.loop_budget.max_total_input
        tier = 0
        if cap is not None:
            used = self.loop_budget.total_input + self.loop_budget._closing_reserve(
                size, self.loop_budget.admission_tokens(payload))
            tier = max((t for t in CUMULATIVE_NOTICE_TIERS if used >= cap * t), default=0)
        returned_ids = {m.get('tool_call_id') for m in messages if m.get('role') == 'tool'}
        pending_tools = any(call.get('id') not in returned_ids for m in messages
                            for call in m.get('tool_calls', []))
        if pending_tools:
            return
        table_items = self.item_contract is not None and self.item_contract['object_collection'] == 'table_objects'
        self.budget_pressure = bool(table_items and pressure)
        remind = bool(tools and ((table_items and self.item_snapshot is not None) or
            (self.section_item is None and self.reads_since_submit and (self.reads_since_submit >= 2 or pressure))))
        if remind:
            count = len(self.table['rows']) if self.table else 0
            if table_items:
                remaining = self.items_remaining()
                content = (
                    f'[宿主逐项审核提醒] 已保存{len(self.item_rows)}项，尚余{remaining}项。'
                    + self.remaining_requirements()
                    + ('请按以下具体原因纠正一次依据、标签或与规则矛盾的项，可补读对应原文、按规则原文重判或改判需人工；start_row使用已保存项数；其他已保存项不可改写：'+json.dumps(self.item_correction_rows(),ensure_ascii=False) if self.item_correction_pending else
                       '全部检查项已保存，请停止读取和提交行；宿主将结束循环，无需额外确认。' if remaining == 0 else
                       '依据已齐的项立即用append_table_rows保存，再查下一项；依据未齐的项可补读，读不到对应原文就提交需人工并写明缺口；'
                       '不得重复或改写已保存项。'
                       + ('输入额度已用到65%，读取暂停，请先保存。' if pressure else '')))
                self._append_reminder(messages, self._with_cumulative_notice(content, tier))
                return
            content = (
                f'[宿主表格提交提醒] 已连续读取{self.reads_since_submit}次，已保存{count}行。'
                + ('输入预算已达到65%，' if pressure else '')
                + '请先用append_table_rows提交已读资料中整理出的行，再读下一节；'
                '已提交的行会被平台保存。每行仍须实际交付的source_ref与逐字原文，'
                '连续两次读取后续读暂停；没有相关条目须提交rows=[]与no_entries_reason，禁止为了提交而编造行。')
            self._append_reminder(messages, self._with_cumulative_notice(content, tier))
        elif self.reminder is not None:
            self.reminder = None

    def _with_cumulative_notice(self, content, tier):
        if tier <= getattr(self, 'cumulative_notice_tier', 0):
            return content
        self.cumulative_notice_tier = tier
        return content + f'累计输入额度（含收尾预留）已用到{round(tier*100)}%，先把已查清的项保存，再继续查剩下的。'

    def _append_reminder(self, messages, content):
        if self.reminder is None or self.reminder['content'] != content:
            self.reminder = dict(role='system', content=content)
            messages.append(self.reminder)

    def can_finish_items(self):
        """Only a fully saved frozen table may omit the empty model acknowledgement.

        This is loop termination, not evidence acceptance. finish() still revalidates
        the input and source permissions and builds the original evidence floor.
        """
        if (self.item_contract is None or self.item_contract['object_collection'] != 'table_objects'
                or self.item_snapshot is None or self.item_correction_pending or self.pending_rejection):
            return False
        expected = {(o, c) for o in self.item_snapshot['object_ids']
                    for c in self.item_snapshot['check_ids']}
        return bool(expected) and set(self.item_rows) == expected

    def submission_progress(self):
        if self.item_contract is not None:
            return tuple(sorted(self.item_digests.items()))
        return (len(self.table['rows']) if self.table else 0,
            bool(self.section_no_entries), bool(self.section_checked))

    def recover_length_rows(self, output):
        """Only complete JSON rows enter the existing identity/evidence validator.

        A partial tool-call argument is never passed here. Its protocol retry
        must supply a complete call before any row is accepted.
        """
        try:
            value = json.loads(output)
        except (TypeError, ValueError):
            value = _recover_rows(output)
        if not isinstance(value, dict) or not isinstance(value.get('rows'), list):
            return dict(ok=False, recovered_rows=0)
        start = value.get('start_row', 0)
        if isinstance(start, str) and start.isdigit():
            start = int(start)
        if type(start) is not int:
            return dict(ok=False, recovered_rows=0)
        accepted = 0
        for offset in range(0, min(len(value['rows']), 10000), 100):
            receipt = self.append(dict(start_row=start+offset,
                columns=value.get('columns') or self.expected_columns,
                rows=value['rows'][offset:offset+100]))
            if not receipt.get('ok'):
                return dict(**receipt, recovered_rows=accepted)
            accepted += len(value['rows'][offset:offset+100])
        return dict(ok=True, recovered_rows=accepted,
            next_start_row=len(self.item_rows) if self.item_contract else len(self.table['rows']) if self.table else 0)

    def append(self, args):
        if self.item_contract is not None:
            return self._append_items(args)
        # Fixed columns are host-owned; the first uncontracted batch still declares them.
        if isinstance(args, dict) and 'columns' not in args:
            args = dict(args, columns=self.expected_columns or (self.table['columns'] if self.table else None))
        count = len(self.table['rows']) if self.table else 0
        expected = self.expected_columns or (self.table['columns'] if self.table else None)
        empty_paused = False

        def receipt(ok, *, issues=(), **extra):
            saved = len(self.table['rows']) if self.table else 0
            return dict(ok=ok, saved_rows=saved, next_start_row=saved,
                expected_columns=expected, issues=list(issues),
                notice=f'已保存 {saved} 行，下一批 start_row 应为 {saved}。' +
                    ('已保存，无需重复；请继续读取或提交下一批。' if extra.get('already_saved') else '') +
                    ('本批未保存，请按 issues 修正后重试。' if not ok else '') +
                    (f'续读已暂停：若本节确无条目，保持columns、start_row={saved}、rows=[]，'
                     '填写no_entries_reason后重试；确认后可续读，禁止编造行。' if not ok and empty_paused else ''), **extra)

        issues = []
        try:
            if not isinstance(args, dict):
                raise ValueError('structured_table_invalid')
            columns, rows = args.get('columns'), args.get('rows')
            _validate_shape(dict(columns=columns, rows=[]))
            if expected is not None and columns != expected:
                issues.append(dict(field='columns', fix=f'保持已保存栏目及顺序：{expected}。'))
                raise ValueError('columns_mismatch')
            start = args.get('start_row')
            if isinstance(start, str) and start.strip().isdigit():
                # Models often send integers as JSON strings; the batch offset
                # meaning is unchanged, so normalise before every later check.
                start = args['start_row'] = int(start.strip())
            if rows == [] and type(start) is int and start == count:
                empty_paused = self.reads_since_submit >= 2
                no_entries = args.get('no_entries_reason')
                if self.section_item is not None:
                    if count and args.get('complete') is True:
                        self.pending_rejection=False
                        return receipt(True, complete=True, read_batch_closed=False)
                    if not isinstance(no_entries,str) or not no_entries.strip():
                        issues.append(dict(field='no_entries_reason',fix='无条目时填写1至1000字原因；已有保存行要结束则提交rows=[]、complete=true。'))
                        raise ValueError('no_entries_reason_required')
                    if len(no_entries)>1000:
                        issues.append(dict(field='no_entries_reason',fix='原因缩短至1000字内。'))
                        raise ValueError('no_entries_reason_too_long')
                    checked=args.get('checked_ranges')
                    if checked not in (self.section_item['primary'],[dict(range_index=i) for i in range(len(self.section_item['primary']))]):
                        issues.append(dict(field='checked_ranges',fix='提交全部主范围编号：'+str([dict(range_index=i) for i in range(len(self.section_item['primary']))])))
                        raise ValueError('checked_ranges_incomplete')
                    self.pending_rejection=False
                    self.section_no_entries=no_entries
                    self.section_checked=args.get('checked_ranges')
                    self.table=dict(columns=columns,rows=[]) if self.table is None else self.table
                    return receipt(True,read_batch_closed=False,no_entries_reason=no_entries,complete=True)
                if not (isinstance(no_entries, str) and no_entries.strip()):
                    # The read gate only exists to stop endless reading; an empty
                    # batch after a real read already says "no entries here".
                    no_entries = '模型提交空批，未说明原因（平台记录为本节无条目）'
                if self.reads_since_submit and len(no_entries) <= 1000:
                    if hasattr(self, 'steps'):
                        self.steps.append(dict(tool='table_read_no_entries', reads=self.reads_since_submit,
                            source_refs=sorted(self.active_read_refs - {None}), reason=no_entries))
                    self.pending_rejection = False
                    return receipt(True, read_batch_closed=True, no_entries_reason=no_entries)
            if not isinstance(rows, list) or not rows or len(rows) > 100:
                issues.append(dict(field='rows', fix='每批提交1至100行；建议1至10行。'
                    + ('若本节确无条目，请填写 no_entries_reason（一句话说明本节为何无条目），'
                       '原因须为1至1000字的非空文字；保持columns及start_row=已保存行数，提交rows=[]。'
                       '须先实际读取，确认后可续读，禁止编造行。' if rows == [] else '')))
                raise ValueError('batch_row_limit')
            for i, row in enumerate(rows):
                location = dict(row_index=(args['start_row'] + i if type(args.get('start_row')) is int else i),
                    batch_row_index=i)
                if not isinstance(row, dict) or not isinstance(row.get('cells'), dict):
                    issues.append(dict(**location, field='cells', fix='每行提供cells对象，键必须与columns一致。'))
                    continue
                missing, extra = sorted(set(columns)-set(row['cells'])), sorted(set(row['cells'])-set(columns))
                if missing or extra:
                    issues.append(dict(**location, field='cells', missing_fields=missing, extra_fields=extra,
                        fix=f'补齐缺少栏目{missing}，删除额外栏目{extra}；cells键必须与columns一致。'))
                for field, value in row['cells'].items():
                    if not isinstance(value, (str, int, float, type(None))) or isinstance(value, bool):
                        issues.append(dict(**location, field='cells.'+str(field),
                            fix='单元格改为文字、数字或null；依据数组放在每行basis中。'))
            if issues:
                raise ValueError('structured_table_row_invalid')
            start = args.get('start_row')
            digest = hashlib.sha256(json.dumps(dict(columns=columns, rows=rows),
                ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if type(start) is int and (start, digest) in self.saved_batches:
                self.pending_rejection = False
                original = self.saved_batches[start, digest]
                return receipt(True, already_saved=True, **original)
            if type(start) is not int or start != count:
                issues.append(dict(field='start_row', received=start,
                    fix=f'start_row改为{count}，只提交尚未保存的行；已保存的原批次按原start_row重试可幂等确认。'))
                raise ValueError('start_row_mismatch')
            if count + len(rows) > 10000:
                issues.append(dict(field='rows', fix=f'最多保存10000行，目前还可保存{10000-count}行。'))
                raise ValueError('batch_row_limit')
            table, floor = qualify_table(args, registry=self.registry, run_id=self.run_id,
                                        read_windows=self.read_windows)
        except (ValueError, TypeError, AttributeError) as exc:
            self.pending_rejection = True
            if not issues:
                issues.append(dict(field='columns', fix='columns提供1至100个不重复的非空文字栏目，每个不超过120字。'))
            extra={}
            if str(exc)=='batch_row_limit':
                from app.services.runtime_limit_visibility import safe_hit as hit
                extra['limit_hits']=[hit('object_count_cap',phase='submit',limit_key='table.saved_rows',
                    effective_value=10000,used=count,attempted=len(args.get('rows') or []),unit='rows',
                    measurement='actual',source='platform_default',effect='incomplete',
                    unfinished=[dict(kind='unsubmitted',known=True,remaining=len(args.get('rows') or []))])]
            return receipt(False, error=str(exc), issues=issues,**extra)
        self.pending_rejection = False
        if self.table is None:
            self.table = dict(columns=columns, rows=[])
            expected = columns
        self.table['rows'].extend(table['rows'])
        self.submitted_refs.update(b['source_ref'] for row in table['rows'] for b in row['basis'])
        for i, finding in enumerate(floor['findings']):
            finding['conclusion'] = f"第{len(self.floor['findings'])+1}行"
            self.floor['findings'].append(finding)
            if finding['gap_reasons']:
                issues.append(dict(row_index=count+i, batch_row_index=i, field='basis',
                    reasons=finding['gap_reasons'],
                    fix='本行已保存为需人工，不要重发；后续行的basis须为数组，source_ref复制本次工具实际返回编号，'
                        'quote逐字复制同一编号已交付原文，page_no/document_id/document_name须与该来源一致。'
                        '已有行需人工核实，不会因后续读取而自动升级。'))
                issues.extend(dict(row_index=count+i, batch_row_index=i, field=claim['field'],
                    fix='本行已保存为需人工；'+claim['fix']) for claim in finding['rejected_citations'] if 'field' in claim)
        self.floor['needs_manual'] |= floor['needs_manual']
        original = dict(needs_manual=floor['needs_manual'], issues=issues)
        self.saved_batches[start, digest] = original
        return receipt(True, already_saved=False, read_batch_closed=True, **original)

    def finish(self, output, *, reason=None, reading_progress=()):
        if self.item_contract is not None:
            return self._finish_items(output, reason=reason)
        if self.section_item is not None:
            from app.services.document_section_organize import finish_section
            try: value=json.loads(output) if isinstance(output,str) else output
            except (ValueError,TypeError): value={};reason=reason or 'invalid_json'
            if self.table is None and self.expected_columns:
                self.table=dict(columns=deepcopy(self.expected_columns),rows=[])
            if self.table is None:
                table,floor=qualify_table_submission(value,registry=self.registry,run_id=self.run_id,reason=reason,read_windows=self.read_windows)
            else:
                table,floor=deepcopy(self.table),deepcopy(self.floor)
                if not isinstance(value,dict) or value.get('complete') is not True: reason=reason or 'invalid_json'
            if self.pending_rejection: reason=reason or 'invalid_row'
            return finish_section(table,floor,item=self.section_item,sources=self.section_deliveries,
                reading_progress=reading_progress,reason=reason,
                no_entries_reason=(value or {}).get('no_entries_reason') or self.section_no_entries,
                checked_ranges=(value or {}).get('checked_ranges') or self.section_checked)
        if self.pending_rejection:
            reason = reason or 'invalid_row'
        if self.table is None:
            return qualify_table_submission(output, registry=self.registry, run_id=self.run_id,
                reason=reason, reading_progress=reading_progress, read_windows=self.read_windows)
        try:
            ack = json.loads(output)
        except (ValueError, TypeError):
            ack = None
        if not isinstance(ack, dict) or set(ack) != {'complete'} or ack['complete'] is not True:
            reason = reason or 'invalid_json'
        return mark_completion(deepcopy(self.table), deepcopy(self.floor), reason=reason,
            reading_progress=reading_progress)


    def bind_items(self, record_input, version_id):
        from app.services.check_items_contract import freeze
        from app.services.patient_record_run_context import revalidate
        self.item_input = record_input
        self.registry = record_input.registry
        self.item_snapshot = freeze(self.item_contract, record_input.delivery.expected,
            complete=record_input.delivery.expected_complete,
            generation={k:record_input.context.get(k) for k in ('generation_id','structure_id','parse_run_id','terminology_ref')},
            context=record_input.context, version_id=version_id)
        if getattr(record_input, 'source_rows', False):
            from app.services.check_items_contract import digest
            from app.services.packet_v2_input import source_enumeration_coverage
            frozen = record_input.version['_packet_snapshot']
            self.item_snapshot['object_generation'] = dict(record_input.source_enumeration['identity'],
                structure_id=record_input.context['structure_id'])
            self.item_snapshot['source_enumeration'] = source_enumeration_coverage(record_input.source_enumeration, frozen)
            if fixed := record_input.source_enumeration.get('fixed_calculation'):
                receipt = fixed['receipt']
                self.item_snapshot['fixed_calculation'] = {key: deepcopy(receipt[key]) for key in
                    ('plan_hash', 'receipt_hash', 'source_identity', 'object_mapping_hash')}
            if any(d.get('purpose')=='target' for d in frozen['fact_preparation'].get('classifications') or []):
                self.item_snapshot['target_source_rows'] = deepcopy(frozen['source_rows'])
            from app.services.packet_v2_contract import bound_content
            self.item_snapshot['packet_v2'] = bound_content(frozen)
            self.item_snapshot['snapshot_hash'] = digest({k:v for k,v in self.item_snapshot.items() if k != 'snapshot_hash'})
            if ('target_source_rows' in self.item_snapshot and not getattr(record_input,'target_scope_read_only',False)
                    and record_input.conn is not None):
                from app.services.packet_target_runtime import freeze_scope
                freeze_scope(record_input.conn,self,record_input.version,self.item_snapshot)
        self.item_revalidate = lambda: revalidate(record_input.conn, record_input.context)

    def _object_basis_example(self, cell_ref='c1'):
        if self.allow_cell_refs:
            return json.dumps({'cell_ref': cell_ref}, separators=(',', ':'))
        return '{"source_ref":"对象原文返回编号","quote":"逐字复制该对象原文"}'

    def item_correction_rows(self):
        from app.services.check_items_contract import LABELS, CITATION_CORRECTION_REASONS
        from app.services.evidence_floor_service import ITEM_REASONS
        rows = []
        for o,c in sorted(self.item_correction_pending):
            item = self.item_rows[o,c]
            codes = list(self.item_correction_pending[o,c])
            gaps = [dict(code=g, reason=ITEM_REASONS[g]) for g in codes]
            for gap in gaps:
                if (gap['code'] == 'reference_original_basis_missing'
                        and self.item_contract['object_collection'] == 'table_objects'):
                    gap['fix'] = self._reference_basis_correction(item)
                elif (gap['code'] == 'normative_original_basis_missing'
                        and self.item_contract.get('skill_rule_basis')):
                    gap['fix'] = ('理由正文reason里写技能规则不算依据；技能规则原文也要放进rows[].basis（与cells并列）。'
                        'source_ref复制首轮local_rule_originals中source.check_ids包含本项'
                        + c + '的规则source_ref，quote逐字复制同条text原文；不能引用别项规则。'
                        f'示例：rows[0].basis=[{self._object_basis_example()},'
                        '{"source_ref":"本项规则的source_ref",'
                        '"quote":"逐字复制该条规则text原文"}]。重交完整cells与basis，所有依据仍重新核对。')
                elif gap['code'] == 'citation_rejected':
                    gap['rejected_citations'] = [dict(deepcopy(r), reason=r.get('correction_hint') or CITATION_CORRECTION_REASONS.get(
                        r['code'], '该引用未通过来源/交付核验：'+r['code']+'；请补读有效原文或改判需人工'))
                        for r in item['rejected_citations']]
                    if self.item_contract['object_collection'] == 'table_objects':
                        for rejected in gap['rejected_citations']:
                            if (rejected['code'] == 'invalid_basis_claim' and isinstance(rejected.get('claim'), dict)
                                    and 'cell_ref' in rejected['claim']):
                                if self.allow_cell_refs:
                                    rejected['reason'] += '。对象单元格请复制本次cell_refs中的编号；示例：{"cell_ref":"c4"}，一条basis对应一个单元格，不附加quote等字段。'
                                else:
                                    # Keep the submitted claim in the ledger, outside the model-facing receipt.
                                    rejected.pop('claim')
                                    rejected['reason'] += '。对象原文使用table_originals中实际返回的source_ref与逐字quote。'
                elif gap['code'] == 'literal_claim_unverified':
                    gap['unverified_mentions'] = deepcopy(item['unverified_mentions'])
                elif gap['code'] == 'rule_inconsistent' and item.get('consistency_review'):
                    gap.update(deepcopy(item['consistency_review']))
                elif gap['code'] == 'reference_tool_basis_missing':
                    tools = [tool for tool, state in item['host_reference_checks'].items()
                        if state.get('hit') and not any(b.get('channel') == tool for b in item['basis'])]
                    gap['fix'] = ('将命中的参考资料工具（' + '、'.join(tools)
                        + '）返回编号source_ref及逐字原文quote放进basis；仅在reason写编号不能替代。'
                        '无法引用则改判需人工并说明缺口。')
            rows.append(dict(object_id=o, check_id=c, code=codes[0], gap_codes=codes, gaps=gaps,
                expected_prefix='【'+LABELS[item.get('proposed_conclusion_code',item['conclusion_code'])]+'】',
                reason=item['reason'],
                fix='按上述缺口补读并引用对应对象/资料原文后重交，或改判需人工并说明缺口；reason须以所选结论对应中文标签开头。每项每种缺口仅提供一次纠正，重新提交完整cells与basis，全部依据重新核验；仅提交收尾禁止补读，只能引用此前实际交付原文。start_row使用next_start_row，其他已保存项不可改写。'))
        return rows

    def _reference_basis_correction(self, item):
        # Resolve aliases only to explain feedback. Prose markers never become
        # accepted basis, and the model must still copy and submit the quote.
        fix = ('理由正文reason里的[[source:…]]标记不算依据。将支持本项的资料原文放进'
            'rows[].basis数组（与cells并列）：source_ref复制该资料返回编号，quote逐字复制同条content原文。'
            f'示例：rows[0].basis=[{self._object_basis_example()},'
            '{"source_ref":"该资料返回编号",'
            '"quote":"逐字复制该条content中的原文"}]。')
        seen = set()
        for marker in re.findall(r'\[\[source:([^\]]+)\]\]', item['reason']):
            ref = original_ref(self.registry, marker)
            window = self.registry.delivery_windows.get(ref)
            if (ref in seen or not window or not window.get('actually_sent') or not window.get('sent_ranges')
                    or window['source'].get('source_role') != 'reference'
                    or window['source'].get('origin_run_id') != self.run_id):
                continue
            seen.add(ref)
            number = re.fullmatch(r'src([1-9][0-9]*)-[A-Za-z0-9]+', ref)
            label = '第'+number[1]+'条资料' if number else '已交付资料'
            fix += ('你在理由正文引用的是'+label+'（source_ref='+marker+'），'
                '请把支持本项的那段逐字原文放进该行basis的quote，并在同条basis填写此source_ref。')
        return fix + '不能取得支持本项的原文则改判需人工；重交完整cells与basis，全部依据仍须核对。'

    def _offer_item_correction(self, key, gaps):
        from app.services.check_items_contract import CORRECTABLE_ITEM_GAPS
        offered = []
        for gap in gaps:
            identity = (*key, gap)
            if gap in CORRECTABLE_ITEM_GAPS and identity not in self.item_correction_offered:
                self.item_correction_offered.add(identity)
                offered.append(gap)
        if offered:
            self.item_correction_pending.setdefault(key, []).extend(offered)
            self._count_item_correction(key, offered)

    def _count_item_correction(self, key, gaps, *, corrected=None):
        for gap in gaps:
            counts = self.item_correction_counts.setdefault(gap, dict(offered=0, attempts=0, successes=0))
            success = corrected is not None and gap not in corrected['gap_reasons']
            counts['offered' if corrected is None else 'attempts'] += 1
            counts['successes'] += int(success)
            if hasattr(self, 'steps'):
                self.steps.append(dict(tool='check_item_correction', object_id=key[0], check_id=key[1],
                    gap_code=gap, event='offered' if corrected is None else 'attempted', success=success,
                    **(dict(conclusion_code=corrected['conclusion_code'], remaining_gaps=list(corrected['gap_reasons']))
                       if corrected is not None else {})))

    def _append_items(self, args):
        if self.item_snapshot is not None and self.item_snapshot.get('packet_v2') is not None:
            from app.services.packet_layered_evidence import append
            return append(self, args)
        from app.services.check_items_contract import COLUMNS, CODES, digest, validate_snapshot, ItemIdentityError, resolve_item_basis, literal_gaps, reason_object_claims, observed_reference_checks
        from app.services.evidence_floor_service import qualify_item
        if self.item_snapshot is None:
            raise ItemIdentityError('check_items_snapshot_missing')
        validate_snapshot(self.item_snapshot)
        self.item_revalidate()
        saved = len(self.item_rows)
        unchanged_corrections = []
        submission_digest = digest(args)

        def abandon_unchanged_correction(key):
            if key in self.item_correction_pending:
                offered = self.item_correction_pending.pop(key)
                self._count_item_correction(key, offered, corrected=self.item_rows[key])
                unchanged_corrections.append(dict(object_id=key[0], check_id=key[1]))

        def receipt(ok, **extra):
            count = len(self.item_rows)
            notice = f'已保存{count}项；下一批start_row={count}。依据缺口的项已保留待人工；仅correction_rows所列项允许一次完整重交，其他已保存项不可改写。'
            if (extra.get('error') == 'check_items_no_entries_reason_required'
                    and self.item_contract['object_collection'] == 'table_objects'
                    and count == len(self.item_snapshot['object_ids'])*len(self.item_snapshot['check_ids'])):
                notice += ('全部检查项已保存；rows=[]不能纠正已有项。'
                    '有新依据则只按correction_rows重交完整cells与basis；'
                    '没有新依据、决定保留待人工时，直接输出{"complete":true}，不要反复提交空rows。')
            if unchanged_corrections:
                extra['unchanged_correction_pairs'] = deepcopy(unchanged_corrections)
                notice += '本次原样重交的项内容与已保存相同，不算纠正；本次纠正机会已结束。没有新依据就保留待人工，按 next_start_row 继续或结束。'
            if not ok or extra.get('rejected_rows'):
                if submission_digest in self.rejected_item_batches:
                    notice += '这一批上次已被拒绝，原因如下，请按原因修改后再交，不要原样重复；查看issues、rejected_rows中的具体字段及correction_rows。'
                self.rejected_item_batches.add(submission_digest)
            return dict(ok=ok, saved_rows=count, next_start_row=count, expected_columns=COLUMNS,
                remaining_pairs=len(self.item_snapshot['object_ids'])*len(self.item_snapshot['check_ids'])-count,
                notice=notice,
                correction_rows=self.item_correction_rows(), correction_counts=deepcopy(self.item_correction_counts), **extra)
        try:
            cell_locations = {}
            args = expand_submission(args, registry=self.registry, columns=COLUMNS,
                object_ids=self.item_snapshot['object_ids'],
                frozen_object=getattr(self.item_input, 'frozen_object', None), cell_locations=cell_locations)
        except ValueError as exc:
            issue = (dict(field='basis.cell_ref', fix='使用当前对象唯一单元格引用，或source_ref与逐字quote。')
                     if self.allow_cell_refs else dict(field='basis', fix='提供对象原文返回的source_ref与逐字quote。'))
            return receipt(False, error=str(exc), issues=[issue])
        if (not isinstance(args, dict) or args.get('columns') != COLUMNS
                or not isinstance(args.get('rows'),list) or len(args['rows']) > 100
                or type(args.get('start_row')) is not int):
            issues = []
            values = args if isinstance(args, dict) else {}
            if not isinstance(args, dict):
                issues.append(dict(field='arguments', fix='工具参数须为JSON对象。'))
            if values.get('columns') != COLUMNS:
                issues.append(dict(field='columns', expected=COLUMNS, fix='columns须为数组本身，不是字符串；按expected_columns原样传入，保持顺序。示例：columns='+json.dumps(COLUMNS,ensure_ascii=False)))
            if not isinstance(values.get('rows'), list) or len(values['rows']) > 100:
                issues.append(dict(field='rows', fix=(
                    'rows须为数组本身，不是字符串，每批最多100项；每项包含cells与basis，cells填写本项真实编号与结论。'
                    '示例：rows=[{"cells":{"object_id":"当前对象编号","check_id":"检查项编号","conclusion_code":"no_concern",'
                    '"conclusion":"未见可疑","reason":"【未见可疑】已核对原文","recommendation":""},"basis":['
                    + self._object_basis_example('c4') + ']}]')))
                if isinstance(values.get('rows'), str):
                    try:
                        json.loads(values['rows'])
                    except json.JSONDecodeError as exc:
                        issues[-1]['json_error'] = dict(line=exc.lineno, column=exc.colno, message=exc.msg)
                        issues[-1]['fix'] = (
                            f'本次rows字符串不是合法JSON（第{exc.lineno}行第{exc.colno}列：{exc.msg}），未保存这一批。'
                            '请重新构造数组，先只提交一个检查项；数组中每行都是含cells与basis的完整对象，多行时逐个包在{}内并用逗号分隔。'
                            'columns与rows同层，object_id放在cells内；不要原样重交错误字符串。'
                            + issues[-1]['fix'])
            if type(values.get('start_row')) is not int:
                issues.append(dict(field='start_row', expected=saved, fix='start_row须为整数，使用next_start_row。'))
            return receipt(False, error='check_items_envelope_invalid', issues=issues)
        start, rows = args['start_row'], args['rows']
        if rows == []:
            reason = args.get('no_entries_reason')
            if (start != saved or not self.reads_since_submit or not isinstance(reason, str)
                    or not reason.strip() or len(reason) > 1000):
                return receipt(False, error='check_items_no_entries_reason_required')
            if hasattr(self, 'steps'):
                self.steps.append(dict(tool='table_read_no_entries', reads=self.reads_since_submit, reason=reason))
            return receipt(True, read_batch_closed=True, no_entries_reason=reason)
        batch_digest = digest(rows)
        if (start,batch_digest) in self.saved_batches:
            # A batch replay must match the current row, not an older version
            # preceding a changed correction or a newly discovered gap.
            replayed = {digest(row) for row in rows}
            for key in list(self.item_correction_pending):
                if self.item_digests[key] in replayed:
                    abandon_unchanged_correction(key)
            return receipt(True, already_saved=True, accepted_pairs=[], rejected_rows=[])
        if start != saved:
            return receipt(False, error='start_row_mismatch')
        checks = {c['check_id']:c for c in self.item_snapshot['checks']}
        accepted, rejected, already = [], [], []
        for index,row in enumerate(rows):
            key = None
            issues = []
            if isinstance(row,dict) and isinstance(row.get('cells'),dict):
                cells = row['cells']
                o,c = cells.get('object_id'),cells.get('check_id')
                if isinstance(o,str) and isinstance(c,str) and o in self.item_snapshot['object_ids'] and c in checks:
                    key = (o,c)
            if (not isinstance(row,dict) or set(row) != {'cells','basis'} or not isinstance(row.get('cells'),dict)
                    or set(row['cells']) != set(COLUMNS) or any(not isinstance(v,str) for v in row['cells'].values())
                    or row['cells'].get('conclusion_code') not in CODES or not row['cells'].get('conclusion','').strip()):
                error = 'invalid_item_submission'
                path = f'rows[{index}]'
                if not isinstance(row, dict):
                    issues.append(dict(field=path, fix='每行须为包含cells与basis的对象。'))
                else:
                    for field in sorted({'cells','basis'} - row.keys()):
                        issues.append(dict(field=path+'.'+field, fix='缺少必填字段。'))
                    for field in sorted(row.keys() - {'cells','basis'}):
                        issues.append(dict(field=path+'.'+field, fix='行对象仅含cells与basis，移除此额外字段。'))
                    cells = row.get('cells')
                    if not isinstance(cells, dict):
                        issues.append(dict(field=path+'.cells', fix='cells须为对象，字段按expected_columns填写。'))
                    else:
                        for field in sorted(set(COLUMNS) - cells.keys()):
                            issues.append(dict(field=path+'.cells.'+field, fix='缺少必填单元格，按expected_columns补齐字符串值。'))
                        for field in sorted(cells.keys() - set(COLUMNS)):
                            issues.append(dict(field=path+'.cells.'+field, fix='移除此额外单元格，字段须与expected_columns一致。'))
                        for field, value in cells.items():
                            if not isinstance(value, str):
                                issues.append(dict(field=path+'.cells.'+field, fix='单元格值须为字符串。'))
                        if cells.get('conclusion_code') not in CODES:
                            issues.append(dict(field=path+'.cells.conclusion_code', expected=sorted(CODES), fix='使用列出的结论代码。'))
                        if not isinstance(cells.get('conclusion'), str) or not cells['conclusion'].strip():
                            issues.append(dict(field=path+'.cells.conclusion', fix='填写非空结论字符串。'))
            elif key is None:
                error = 'unknown_object_or_check'
            else:
                normalized = dict(cells=deepcopy(row['cells']),basis=deepcopy(row['basis']))
                row_digest = digest(normalized)
                correcting = key in self.item_correction_pending
                previous = deepcopy(self.item_rows.get(key)) if correcting else None
                if key in self.item_rows and (not correcting or row_digest == self.item_digests[key]):
                    if row_digest == self.item_digests[key]:
                        abandon_unchanged_correction(key)
                        already.append(dict(object_id=key[0],check_id=key[1]))
                        continue
                    # Never replace first content. Conflict makes the saved decision unresolved.
                    item, finding = self.item_rows[key],self.item_findings[key]
                    if 'result_conflict' not in item['gap_reasons']:
                        item['gap_reasons'].append('result_conflict')
                        finding['gap_reasons'] = list(item['gap_reasons'])
                        item['review_reasons'].append('同一对象检查项收到冲突结果，保留首条并需人工核实')
                        finding['review_reasons'] = list(item['review_reasons'])
                        item.setdefault('proposed_conclusion_code',item['conclusion_code'])
                        item.setdefault('proposed_conclusion',item['conclusion'])
                        item.update(conclusion_code='manual_required',evidence_floor_verdict='需人工')
                        finding['verdict'] = '需人工'
                    error = 'duplicate_pair'
                else:
                    try:
                        kwargs=dict(registry=self.registry, run_id=self.run_id,
                            context=self.item_input.context,conn=self.item_input.conn,delivery=self.item_input.delivery,
                            source_ranges=getattr(self.item_input,"source_ranges",None),
                            packet_scope=getattr(self.item_input,"packet_scope",False), check_id=key[1])
                        basis, bad = resolve_item_basis(row['basis'], cell_locations=cell_locations.get(index), **kwargs)
                        if self.item_contract['object_collection'] != 'table_objects' and not any(b['role'] == 'object_original' for b in basis):
                            inferred = reason_object_claims(row['cells'],self.item_snapshot,self.registry)
                            recovered, failed = resolve_item_basis(inferred, **kwargs)
                            basis.extend(dict(b,derived_from='reason_delivered_quote') for b in recovered)
                            bad.extend(dict(b,derived_from='reason_delivered_quote') for b in failed)
                    except ItemIdentityError as exc:
                        exc.details.update(object_id=key[0],check_id=key[1],row_index=index)
                        raise
                    table_domain = self.item_contract['object_collection'] == 'table_objects'
                    gaps = [] if table_domain else literal_gaps(row['cells'],basis,
                        searches=getattr(getattr(self.item_input.delivery, 'search_mentions', None), 'receipts', ()))
                    scope_gaps = []
                    packet_scope = getattr(self.item_input, "packet_scope", False)
                    if packet_scope and self.item_input.input_gaps:
                        # Partial reference coverage cannot erase a directly supported
                        # issue. Only accepted originals qualify; all other floors
                        # (ownership, literal claims, rejected citations) still apply.
                        roles = {b['role'] for b in basis}
                        supported_issue = (row['cells']['conclusion_code'] == 'issue'
                            and 'object_original' in roles
                            and bool(roles & {'reference_original', 'local_rule_original'}))
                        partial_reference_only = all(g in {
                            'packet_reference_incomplete_section', 'read_limit'
                        } for g in self.item_input.input_gaps)
                        if not (supported_issue and partial_reference_only):
                            scope_gaps.append("input_gap")
                    if table_domain:
                        if not packet_scope and self.item_input.input_gaps:
                            dependencies = (self.item_input.frozen_object or {}).get('check_fields', {}).get(key[1])
                            if any(not dependencies or gap.get('field') in dependencies or not gap.get('field')
                                   for gap in self.item_input.input_gaps):
                                scope_gaps.append('input_gap')
                        from app.services.check_items_contract import object_basis_present
                        if any(b['role']=='object_original' for b in basis) and not object_basis_present(self.item_snapshot,key[0],basis,self.registry):
                            scope_gaps.append('object_original_not_for_object')
                    if getattr(self.item_input, 'object_scope', None) is not None:
                        from app.services.check_items_contract import object_basis_present
                        if not object_basis_present(self.item_snapshot, key[0], basis, self.registry,
                                parent_snapshot=self.item_input.object_scope['snapshot']):
                            scope_gaps.append('object_original_not_for_object')
                    draft = deepcopy(row['cells'])
                    if draft['conclusion_code'] == 'no_concern' and checks[key[1]].get('no_concern_requires_tools'):
                        draft['host_reference_checks'] = observed_reference_checks(checks[key[1]],
                            reference_tools_called=self.reference_tools_called,
                            reference_tools_unverified=self.reference_tools_unverified,
                            reference_tools_hit=self.reference_tools_hit)
                    item,finding = qualify_item(draft,checks[key[1]],basis,bad,gaps,scope_gaps,
                        object_collection=self.item_snapshot['object_collection'])
                    if correcting:
                        offered = self.item_correction_pending.pop(key)
                        item['submission_correction'] = dict(previous_submission=previous, attempts=1,
                            gap_codes=offered, cleared_gap_codes=[g for g in offered if g not in item['gap_reasons']])
                        if 'conclusion_reason_inconsistent' in offered:
                            item['reason_correction'] = deepcopy(item['submission_correction'])
                        self._count_item_correction(key, offered, corrected=item)
                    self._offer_item_correction(key, item['gap_reasons'])
                    self.item_rows[key],self.item_findings[key],self.item_digests[key] = item,finding,row_digest
                    self.submitted_refs.update(b['source_ref'] for b in basis)
                    accepted.append(dict(object_id=key[0],check_id=key[1]))
                    continue
            rejection = dict(index=index,code=error)
            if issues:
                rejection['issues'] = issues
            if key:
                rejection.update(object_id=key[0],check_id=key[1])
            rejected.append(rejection)
        self.item_rejections.extend(rejected)
        self._review_saved_items()
        if not rejected:
            self.saved_batches[start,batch_digest] = True
        # Keep legacy tool progress code usable without duplicating storage ownership.
        self.table = dict(columns=COLUMNS,rows=list(self.item_rows.values()))
        return receipt(True, accepted_pairs=accepted, rejected_rows=rejected, already_saved_pairs=already,
            read_batch_closed=bool(accepted), needs_manual=any(i['gap_reasons'] for i in self.item_rows.values()))

    def _finish_items(self, output, *, reason=None):
        from app.services.check_items_contract import MARKER, SCHEMA, validate_snapshot
        validate_snapshot(self.item_snapshot)
        self.item_revalidate()
        from app.services.check_items_contract import authorize_saved_sources, qualify_no_concern_reference_checks
        authorize_saved_sources(self)
        qualify_no_concern_reference_checks(self.item_snapshot, self.item_rows, self.item_findings,
            reference_tools_called=self.reference_tools_called,
            reference_tools_unverified=self.reference_tools_unverified,
            reference_tools_hit=self.reference_tools_hit)
        if not reason:
            try:
                ack = json.loads(output)
            except (ValueError,TypeError):
                ack = None
            if ack != {'complete':True}:
                reason = 'invalid_final_ack'
        from app.services.check_items_contract import build_check_items_report
        objects = {o['object_id']:o for o in self.item_snapshot['objects']}
        missing_reasons = {}
        for o in self.item_snapshot['object_ids']:
            for c in self.item_snapshot['check_ids']:
                key = (o,c)
                if key not in self.item_rows:
                    why = ('cancelled' if reason == 'cancelled' else
                           'invalid_item_submission' if any(r.get('object_id') == o and r.get('check_id') == c for r in self.item_rejections) else
                           'budget_exhausted' if reason in ('input_cap','total_input_cap','cumulative_input_cap','max_steps','max_rounds','time_cap','attempt_cap') else
                           'object_original_not_delivered' if not any(w['actually_sent'] and w['source'].get('source_role')=='object' and
                               any(s.get('unit_id') == w['source'].get('unit_id') and s.get('page_no') == w['source'].get('page_no')
                                   for s in objects[o].get('sources') or []) for w in self.registry.delivery_windows.values()) else
                           'result_not_submitted')
                    missing_reasons[key] = why
        report, floor = build_check_items_report(self.item_snapshot,self.item_rows,self.item_findings,
            missing_reasons,dict(stop_reason=reason,rejected_rows=self.item_rejections,correction_counts=self.item_correction_counts),
            missing_manual=getattr(self, 'item_missing_manual', None),
            input_gap_notes=getattr(self, 'item_input_gap_notes', None))
        if getattr(self.item_input, 'object_scope', None) is not None:
            report['execution_mode'] = 'record_per_object/v1'
        elif (mode := getattr(self, 'item_execution_mode', None)) is not None:
            report['execution_mode'] = mode
        return report,floor


def table_contract(version):
    raw = (version or {}).get('output_schema_json') or (version or {}).get('output_schema') or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    contract = raw.get('result_contract') or {}
    return contract.get('kind') == 'json' and contract.get('export_formats') == ['xlsx']


def qualify_table(output, *, registry=None, sources=None, run_id='', read_windows=()):
    value = json.loads(output) if isinstance(output, str) else deepcopy(output)
    columns, rows = _validate_shape(value)
    served = delivered_sources(registry) if sources is None else sources
    by_ref = {s['source_ref']: s for s in served}
    safe_rows, findings = [], []
    for row in rows:
        accepted, rejected = [], []
        claims = row.get('basis')
        for claim_index, claim in enumerate(claims if isinstance(claims, list) else []):
            source = by_ref.get(str(claim.get('source_ref') or '')) if isinstance(claim, dict) else None
            quote = claim.get('quote') if isinstance(claim, dict) else None
            invalid_field = None
            matched = []
            if not source:
                invalid_field, fix = 'source_ref', '复制本次工具实际交付的source_ref，不能自造编号；需要原文先重新读取。'
            elif not isinstance(quote, str) or not quote.strip() or not (
                    matched := delivered_quote_basis(quote, source, read_windows)):
                invalid_field, fix = 'quote', '逐字复制同一source_ref实际交付的原文；不能改写或引用未交付后文。'
            elif 'page_no' in claim and claim['page_no'] != source['page_no']:
                invalid_field, fix = 'page_no', f"页码须为该来源实际页码{source['page_no']}。"
            else:
                for key in ('document_id', 'document_name'):
                    if key in claim and claim[key] != source.get(key):
                        invalid_field, fix = key, f'复制该来源实际返回的{key}，不要改成其他文档。'
                        break
            if invalid_field:
                rejected.append(dict(reason='citation_rejected', field=f'basis[{claim_index}].{invalid_field}', fix=fix))
            else:
                accepted.extend(dict(kind='kb', source_ref=s['source_ref'], document_id=s['document_id'],
                    document_name=s['document_name'], page_no=s['page_no'], quote=q) for s, q in matched)
        # Locators in individual cells are also claims; a valid row ref cannot
        # excuse a fabricated page embedded in one of its requested columns.
        from app.services.table_finding_evidence import child_basis
        _, cell_rejected = child_basis('\n'.join(str(v or '') for v in row['cells'].values()), served, run_id,
                                      read_windows=read_windows)
        rejected.extend(cell_rejected)
        gaps = (['citation_rejected'] if rejected else []) + ([] if accepted else ['basis_missing'])
        finding = dict(conclusion=f'第{len(safe_rows)+1}行', reason='资料整理行', verdict='需人工' if gaps else '已核对依据',
            require='source_text', basis=accepted, gap_reasons=gaps, review_reasons=[REASONS[g] for g in gaps], rejected_citations=rejected)
        findings.append(finding)
        safe_rows.append(dict(cells=deepcopy(row['cells']), basis=accepted, status=finding['verdict'], review_reasons=finding['review_reasons']))
    table = dict(columns=columns, rows=safe_rows)
    return table, dict(schema_version='evidence_floor/v1', findings=findings, needs_manual=any(f['gap_reasons'] for f in findings))
