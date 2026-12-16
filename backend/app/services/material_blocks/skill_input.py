"""Deterministic encounter input adapter for the existing skill tool loop.

No model calls, topic planning or professional decisions live here. Returned
packets remain candidates until input_sent observes the actual model request.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from difflib import SequenceMatcher
import hashlib
import json
import math
import re
import unicodedata
from datetime import datetime

from jsonschema import Draft202012Validator, ValidationError
from fastapi import HTTPException

from app.core.database import loads_json
from app.services.material_blocks.assembly import DeliverySet, Preparation, prepare_materials, sent_original
from app.services.material_blocks.run_budget import (
    CAL3_ESTIMATE, RunBudget, LIMITS, UNLEDGERED_MODEL_ATTEMPTS, input_fragment_chars,
)
from app.services.material_blocks.runtime import select_materials, item_names
from app.services.material_blocks.transaction import material_connection_scope, validate_report
from app.services.patient_record_output_budget import encoded, paginate, size, OUTPUT_LIMITS, REPEATED_RESULT_NOTICE
from app.services.structured_table_result_service import INPUT_PRESSURE
from app.services.tool_loop_budget import _request_shape
from app.services.tool_runtime.registry import ToolSpec, ToolDispatchResult, Realm, BudgetClass

CONTRACT = 'skill_loop_v1'
READ_TOOLS = frozenset(('patient_record_overview', 'patient_record_list_records',
    'patient_record_search', 'patient_record_read_original', 'patient_record_medication_list'))
# Half the per-call input cap is the default fast gate and the fallback target.
CATALOGUE_INPUT_RATIO = 0.5
SEARCH_RESPONSE_CHARS = 4000
HIT_PAGES_CHARS = 256
DOCUMENT_NAVIGATION_CHARS = 1024
# Free capacity rather than compute: reclaim enough at once to avoid frequent prefix rewrites.
HISTORY_MIN_SAVINGS_RATIO = 0.20
# Findings are durable working memory: retain only a bounded tail of tool data.
# Reclaim in batches to leave append-only prefix-cache growth between rewrites.
# Only near-full requests enter the window; ordinary records keep their history.
RECORD_CONTEXT_WINDOW_TRIGGER_RATIO = 0.85
# Reclaim down to this, so the next rewrite is many rounds away.
RECORD_CONTEXT_WINDOW_TARGET_RATIO = 0.5
# Above this, unrecorded originals go without a warning round.
RECORD_CONTEXT_WINDOW_HARD_RATIO = 0.95
RECORD_FINDING_ARGUMENT_STUB_MIN_TOKENS = 512
RECORD_CONTEXT_WINDOW_NOTICE = '已移出上下文，要点见发现清单；需要原文措辞时按 source_ref 补读'
KB_TOOLS = frozenset(('search_skill_kb', 'read_skill_kb_section'))
# Record text the model may still need; everything else is navigation, cheap to redo.
ORIGINAL_TOOLS = frozenset(('patient_record_read_original', 'patient_record_medication_list'))
RECORD_CONTEXT_WINDOW_WARNING = ('[宿主提醒] 上下文将满，下列原文回执下一轮将移出上下文：{refs}。'
    '其中还要用的内容请现在用 record_finding 记下；移出后需要原文措辞时按 source_ref 补读。')
BASIS_STUB_FIELDS = ('source_ref', 'document_name', 'page_no', 'section_title', 'heading')


def _page_intervals(intervals, *, max_gap=0):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1 + max_gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _page_label(start, end):
    return f'p{start}' if start == end else f'p{start}–{end}'


def _search_hit_pages(match_count, items, unfinished, limit):
    pages = {item.get('page_no') for item in items if type(item.get('page_no')) is int}
    if not pages:
        return None
    intervals = _page_intervals((page, page) for page in pages)
    scope = '已查范围内命中' if unfinished else '本次查询命中'
    prefix = f'{scope}（{match_count}次，{len(items)}个片段） '
    limit = min(limit, HIT_PAGES_CHARS)
    exact = prefix + '、'.join(_page_label(start, end) for start, end in intervals)
    if size({'hit_pages': exact}) <= limit:
        return exact

    # Only gaps present between exact intervals can change the projection.
    gaps = {right[0] - left[1] - 1 for left, right in zip(intervals, intervals[1:])}
    suffix = f'；区间内有命中，共{len(pages)}页'
    for gap in sorted(gaps):
        merged = _page_intervals(intervals, max_gap=gap)
        candidate = prefix + '、'.join(_page_label(start, end) for start, end in merged) + suffix
        if size({'hit_pages': candidate}) <= limit:
            return candidate
    return None


def project_document_navigation(items, limit=DOCUMENT_NAVIGATION_CHARS):
    """Fit whole locators and disclose omitted coverage, including JSON overhead."""
    groups = {}
    for item in items:
        kind = item.get('type') or '未识别'
        intervals, ids = groups.setdefault(kind, ([], []))
        start, end = item.get('start_page'), item.get('end_page')
        if type(start) is int and type(end) is int and 0 < start <= end:
            intervals.append((start, end))
        elif item.get('source_kind') == 'mda_medcase' and item.get('record_document_id'):
            ids.append(item['record_document_id'])
    parts = []
    for kind, (intervals, ids) in groups.items():
        labels = [_page_label(start, end) for start, end in _page_intervals(intervals)] + list(dict.fromkeys(ids))
        for index, label in enumerate(labels):
            prefix = '、' if index else ('；' if parts else '') + kind + ' '
            parts.append(prefix + label)
    if not parts:
        return None

    limit = min(limit, DOCUMENT_NAVIGATION_CHARS)
    full = ''.join(parts)
    if size({'document_navigation': full}) <= limit:
        return full
    omission = '省略{}项，完整目录用patient_record_overview翻页'
    best = omission.format(len(parts))
    prefix = ''
    for included, part in enumerate(parts, 1):
        prefix += part
        candidate = prefix + '；' + omission.format(len(parts) - included)
        if size({'document_navigation': candidate}) > limit:
            break
        best = candidate
    return best if size({'document_navigation': best}) <= limit else None


def _source_refs(content):
    try:
        payload = json.loads(content or '')
    except (ValueError, TypeError):
        return []
    found = []
    def walk(value):
        if isinstance(value, dict):
            ref = value.get('source_ref')
            if isinstance(ref, str) and ref not in found:
                found.append(ref)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(payload)
    return found


def _basis_ref_stubs(content):
    """Citable guideline ids of an evicted knowledge result, without their text."""
    try:
        payload = json.loads(content or '')
    except (ValueError, TypeError):
        return []
    found, seen = [], set()
    def walk(value):
        if isinstance(value, dict):
            ref = value.get('source_ref')
            if isinstance(ref, str) and ref not in seen:
                seen.add(ref)
                found.append({k: value[k] for k in BASIS_STUB_FIELDS
                              if isinstance(value.get(k), (str, int)) and value.get(k) != ''})
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(payload)
    return found


ORIGINAL_REREAD_INSTRUCTION ='需要原文措辞时按回执的 source_ref 补读，不可凭记忆写原文；不要无目的重复读同一页。'
# Declared runs: a whole-page re-read of a page the first packet sent in full.
REREAD_SUPPRESSED_NOTICE = ('该页已在首轮材料 prepared_materials 中完整给出（{where}），请直接引用首轮材料中各行的 source_ref；'
    '本提示不是原文，不能引用。')
REREAD_DELIVERED_NOTICE = ('该页各行已全部给出（首轮材料 prepared_materials 及此前读取，{where}），请直接引用已给出各行的 source_ref；'
    '本提示不是原文，不能引用。')
REREAD_TAIL_NOTICE = '本页前 {rows} 行已在首轮材料 prepared_materials 中给出，可直接引用；以下为其余行。'
# Bound on already-delivered continuation packets skipped in one re-read.
REREAD_TAIL_MAX_PACKETS = 20
FINDING_INSTRUCTION = ('每核实一个条件或线索就调用 record_finding 记录；全部条件都有记录后调用 finish_findings 结束核查，'
    '随后按报告格式提交报告，不为追加佐证反复读取；读过的原文可能被压缩成回执，以发现清单为准。')
FAST_CALL_TARGET = '已交付默认材料和绑定资料足够时直接提交报告；否则同一轮集中请求必要补读/计算/检索后提交，正常目标不超过三次模型调用。'
CATALOGUE_CALL_TARGET = ('本次首条只交付目录与计数：先按需分页取用药清单、读取所需原文并自建事实，再集中提交报告；'
    '取不到清单或原文的条目写not_checked，不为凑完整反复循环。')
FAST_INSTRUCTION = ('默认材料为完整药表、整理字段、字段证据片段、来源绑定起止计算与目录；不代表整份病历已读。facts引用fact_id、计算引用calc_的fact_id、ledger引用entry_id；时长/间隔/剂量换算只能引用平台计算结果，禁止自行算术。已有起止结果不重复计算。'
    + ORIGINAL_REREAD_INSTRUCTION +
    '缺新的出处按read_ref补读，集中必要补读后提交报告。指南推荐药名只引用本问题已交付指南逐字存在的名称。检查范围与专业判断来自skill与绑定资料。')
# Unread first-packet objects: name their exact read arguments, bounded.
PENDING_READS_LIMIT = 20
# Same code select_materials uses when the per-call cap trims a packet.
FIRST_INPUT_GAP = 'first_input_budget'
PENDING_READ_KEYS = ('pending_reads', 'pending_reads_more')
PENDING_READS_INSTRUCTION = ('有对象未随首条交付：材料块 coverage.pending_reads 逐个列出这些对象的原文位置，每项即 patient_record_read_original 的参数，'
    '原样调用（同一轮可并列多项，有continuation时续读）；pending_reads_more 是未列出的位置数，用目录 read_ref 补读。'
    '这类补读不受"正常不超过三次模型调用"限制，读完再提交报告。补读后仍未读到原文的对象不得推测内容，写 gaps（code=coverage_incomplete）交人工，宿主会注明原文未交付。')
CATALOGUE_INSTRUCTION = ('本次病历较大，首条只交付目录第1页、各类别计数与用药总数/分区计数（material_summary）{materials}；'
    '用药清单和用药原文未随本消息交付，没有宿主预备的用药事实（m_开头的fact_id）。按需取用：'
    'patient_record_medication_list 按 cursor 分页读用药清单（page_size 不超过100，has_more=true 时用 next_cursor 继续）；'
    'patient_record_read_original 按 page_no/unit_id 或目录 read_ref 读原文，has_more=true 时按 continuation 续读；{fetch}'
    '目录 has_more=true 时用 prepare_record_materials 的 next_cursor 翻页。读到原文后自建事实：facts 写'
    '{{fact_id:自定（字母、数字、下划线或连字符）,dimension,record_refs:[{{source_ref}}]}}，ledger 的 fact_ids 引用这些事实。'
    '没取到清单或没读原文的药写not_checked，不得推测；只引用实际取回的原文。时长/间隔/剂量换算只能引用平台计算结果，禁止自行算术。'
    '检查范围与专业判断来自skill与绑定资料。')


def medication_summary(listing, delivery, status):
    """Medication counts for catalogue navigation; never evidence or a coverage claim."""
    return dict(total=listing.get('total', len(delivery.expected)), ledger_entries=len(delivery.expected),
        expected_complete=delivery.expected_complete, partitions=deepcopy(listing.get('partitions') or {}),
        undetermined_count=(listing.get('undetermined') or {}).get('count'), status=status)


def bound_kb_results(payload, char_budget):
    """Share exact prefixes across ranked hits; never expose a ref without text."""
    from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text, MAX_KB_CHUNK_CHARS
    hits = [(hit, delivered_text(hit)) for hit in payload.get('results', [])]
    hits = [(hit, text) for hit, text in hits if text.strip()]
    remaining, bounded = max(0, char_budget), []
    for index, (hit, text) in enumerate(hits):
        if remaining <= 0:
            break
        share = min(MAX_KB_CHUNK_CHARS, max(1, remaining // (len(hits) - index)))
        item = {**hit, **render_chunk(text, max_chars=share)}
        if hit.get('truncated'):
            item['original_chars'] = hit.get('original_chars', len(text))
        bounded.append(item)
        remaining -= min(len(text), share)
    truncated = len(bounded) < len(payload.get('results', [])) or any(h.get('truncated') for h in bounded)
    payload.update(results=bounded, total=len(bounded), model_visible_count=len(bounded),
                   content_char_budget=char_budget)
    if truncated:
        payload['limitations'] = list(dict.fromkeys([*payload.get('limitations', []), 'kb_content_truncated']))
        payload['content_budget_notice'] = '检索原文已按预算截短或减少条数；仅已交付原文可引用，缺失部分须补读。'


def config(version):
    value = version.get('skill_config_json', version.get('skill_config'))
    return value if isinstance(value, dict) else loads_json(value, {}) or {}


def enabled(version):
    from app.services.tool_runtime.bound_record_reader import CONTRACT as BOUND_CONTRACT
    return config(version).get('record_reading_contract') in (CONTRACT, BOUND_CONTRACT, 'bound_document_items_v1', 'bound_document_items_per_object_v1')


def default_plan():
    # Neutral navigation defaults. The skill decides which entries/checks apply.
    from app.services.material_blocks.templates import declaration, facts_enabled, ADMISSION_ORIGINAL
    if not facts_enabled():
        # Classification paused: originals only, the model reads the rest on demand.
        return dict(schema_version='material_plan_v1', ledger_mode='not_applicable', blocks=[deepcopy(ADMISSION_ORIGINAL)])
    return dict(schema_version='material_plan_v1', ledger_mode='medication_entries', blocks=[
        declaration('medications', 'record.medications'), declaration('basics', 'record.basics'),
        declaration('diagnoses', 'record.diagnoses'), declaration('procedures', 'record.procedures'),
        declaration('labs', 'record.key_labs')])


def read_tools(version):
    """Read-only navigation is always available; required facts gate the binding."""
    return READ_TOOLS


def skill_report_prompt(context, *, facts_first=True, ledger=True, findings_enabled=False):
    from app.services.patient_record_result_contract import report_prompt
    if not facts_first:
        return report_prompt(context, ledger=ledger)
    base = report_prompt(context, ledger=ledger)
    if findings_enabled:
        base += '\n' + FINDING_INSTRUCTION
    if not ledger:
        return base + (
            '\n[事实优先交付] facts可只写{fact_id}：宿主仅展开本轮实际交付事实的dimension和record_refs；'
            '非计算事实显式填写的来源/区间仍严格校验，错误不自动修复；引用计算结果只需写 fact_id，来源由宿主绑定。issues全部正文用到的事实均须在fact_ids里。'
            'fields是整理候选，只有已交付原文出处经核对才是病历事实；quality、否认与时序不得忽略。'
            '字面分类必须保留原文，不得用模型推断改写；冲突并列交人工，不自行裁决。'
            '时长/间隔等算术只用calculate_record_values返回的来源绑定结果；未取得确定性结果不出计算的硬结论。'
            '无事实代次/字段不完整是资料缺口，不是没有该记录。缺口只阻断依赖该字段的项。'
            + FAST_CALL_TARGET
            + ORIGINAL_REREAD_INSTRUCTION +
            '不为缺口反复循环。'
            '输出紧凑JSON，不重复原文、出处元数据或无关叙述；已形成的问题和人工缺口必须保留。')
    return base + (
        '\n[事实优先交付] facts可只写{fact_id}：宿主仅展开本轮实际交付事实的dimension和record_refs；'
        '非计算事实显式填写的来源/区间仍严格校验，错误不自动修复；引用计算结果只需写 fact_id，来源由宿主绑定。ledger使用entry_id，m_是fact_id，不是entry_id，禁止互换。'
        'ledger每行（包括整药不适用）都须填fact_ids/basis_refs，fact_ids列出该entry的已交付事实；有问题时还引用issue相关事实与指南。'
        '例如ledger:{entry_id:药表entry_id,fact_ids:[该药的fact_id],basis_refs:[{source_ref:实际交付的指南source_ref}]}；出处不是dimensions的字段。'
        'ledger只允许entry_id/verdict/reason/category_code/dimensions/drug_classification/fact_ids/basis_refs；scope_screen等输入导航字段不得复制到输出。'
        '整药not_applicable不要dimensions；类别明确时可只填category_code/reason与出处，格式严格按共用契约。'
        'known的classes必须非空；无法确定类别写unknown和空classes，不得伪装known或合理。'
        'issues全部正文用到的事实均须在fact_ids里；推荐中的具体药品也须有本次指南出处，缺出处时只提出核对动作。'
        'fields是整理候选，只有已交付原文出处经核对才是患者事实；quality、否认与时序不得忽略。'
        '没有目标药写notes及逐药范围例外，不编造遗漏用药问题；范围结论引用完整药表的fact_ids。'
        '医嘱start_time/stop_time只表示医嘱开始/停止，不是实际给药时刻；实际给药记录缺失时，首剂时机必须保留人工缺口。'
        '切口等级等字面分类必须保留原文，不得用模型推断改写；冲突并列交人工，不自行裁决。'
        '剂量/时长等算术只用calculate_record_values返回的来源绑定结果；未取得确定性结果不出计算的硬结论。'
        '无事实代次/字段不完整是资料缺口，不是无疾病/无用药。缺口只阻断依赖该字段的项。'
        + FAST_CALL_TARGET
        + ORIGINAL_REREAD_INSTRUCTION +
        '不为缺口反复循环。'
        '输出紧凑JSON，不重复原文、出处元数据或无关叙述；已形成的问题和人工缺口必须保留。')



def label_terms(label):
    """The words a finding's label names, e.g. 血糖 / 血压 / 电解质 in 血糖/血压/电解质监测记录."""
    return [t for t in re.split(r'[/／、，,（）()\s：:；;]+', label) if len(t) >= 2]


def literal_quote_range(text, quote, offset, allows):
    """Whitespace alone is ignorable; return a real contiguous source interval.

    Keep punctuation, case and every non-whitespace character unchanged. The
    mapping includes internal whitespace in the interval checked for delivery.
    """
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    folded = ''.join(text[i] for i in positions)
    target = ''.join(ch for ch in quote if not ch.isspace())
    if not target:
        return None
    pos = folded.find(target)
    while pos >= 0:
        start, end = positions[pos], positions[pos + len(target) - 1] + 1
        if allows(offset + start, offset + end):
            return start, end
        pos = folded.find(target, pos + 1)
    return None


def looked_for(label, searched):
    """Some search of this run was for what the label names."""
    terms = label_terms(label)
    return any(word in label or any(term in word for term in terms) for word in searched)



def nearest_delivered_quote(text, offset, intervals, quote):
    """The delivered original snippet a non-literal quote most likely meant.

    A quote that differs only in spaces, punctuation or full/half width maps back
    to the original's exact characters; otherwise the longest shared run of at
    least half the quote. The caller still verifies whatever is resubmitted."""
    def folded(segment):
        chars, where = [], []
        for i, ch in enumerate(segment):
            for c in unicodedata.normalize('NFKC', ch).casefold():
                if c.isalnum():
                    chars.append(c); where.append(i)
        return ''.join(chars), where
    target, _ = folded(quote)
    if not target:
        return None
    best = ''
    for start, end in intervals:
        segment = text[max(start - offset, 0):max(end - offset, 0)]
        plain, where = folded(segment)
        position = plain.find(target)
        if position >= 0:
            return segment[where[position]:where[position + len(target) - 1] + 1]
        match = SequenceMatcher(None, segment, quote, autojunk=False).find_longest_match(0, len(segment), 0, len(quote))
        candidate = segment[match.a:match.a + match.size].strip()
        if len(folded(candidate)[0]) * 2 >= len(target) and len(candidate) > len(best):
            best = candidate
    return best[:120] or None

# The unit of a daily count that a written dosing frequency states ('bid' states 2 次/日).
DAILY_COUNT_UNIT = '次/日'


@lru_cache(maxsize=1)
def _frequency_vocabulary():
    from app.services.terminology_vocabulary import load_seed, match_key
    snapshot = load_seed()
    return snapshot, frozenset(match_key(a['text']) for a in snapshot.payload['aliases'] if a['dimension'] == 'frequency')


@lru_cache(maxsize=4096)
def _doses_per_day(span):
    from app.services.terminology_vocabulary import match_term, project_per_day
    projection = project_per_day(match_term(span, 'frequency', _frequency_vocabulary()[0]))
    return Decimal(projection['doses_per_day']) if projection['status'] == 'computed' else None


def written_doses_per_day(text):
    """Daily counts that dosing-frequency spellings in the text state: '20mg bid' -> {2}.

    Each span is read whole by the platform frequency vocabulary, the way a table
    cell is, and must not sit inside a longer Latin word or number. Cross-day
    frequencies (qod) state no daily count; no number is ever inferred otherwise.
    """
    from app.services.terminology_vocabulary import match_key
    spellings = _frequency_vocabulary()[1]
    # 'b.i.d.' and 'q.d.' are the same spellings as 'bid' and 'qd'.
    key = re.sub(r'(?<![a-z0-9.])((?:[a-z]\.)+[a-z]?)(?![a-z0-9])', lambda m: m[1].replace('.', ''), match_key(text))
    def word(i):
        return 0 <= i < len(key) and key[i].isascii() and key[i].isalnum()
    counts = set()
    for start in range(len(key)):
        if key[start].isspace() or (word(start) and (word(start - 1) or key[start-1:start] == '.')):
            continue
        # Spellings and grammar forms ('q8h', '每日2次') are all far shorter than 12.
        for end in range(start + 1, min(len(key), start + 12) + 1):
            span = key[start:end]
            if word(end - 1) and word(end):
                continue
            # Only a listed spelling, or a grammar form (which always carries a number), can match.
            if (span in spellings or any(c.isdigit() for c in span)) and (count := _doses_per_day(span)) is not None:
                counts.add(count)
    return counts


class RecordSkillInput:
    # Delivery counts the same leading source locations the fast path cites.
    DELIVERY_LOCATIONS = 2
    # BoundDocumentInput shares the tool installer without this constructor.
    findings_enabled = False
    supplement_files = ()

    def __init__(self, *, conn, run_id, context, version, tool_set, registry, loop_budget,
                 prompt, user_input, cancelled=lambda: False, findings_enabled=False, llm_kwargs=None):
        from app.services.material_blocks.contracts import validate_plan
        from app.services.material_blocks import supplements
        self.conn, self.run_id, self.context = conn, run_id, deepcopy(context)
        self.version = version
        self.registry, self.loop_budget = registry, loop_budget
        self.cancelled, self.steps = cancelled, []
        self.llm_kwargs = dict(llm_kwargs or {})
        self.findings_enabled = findings_enabled
        self.findings = {}
        # not_found means looked up and not seen: reading a few pages, or searching for
        # something else, is not looking this up.
        self.requested_object_ids = set()
        self.searched = []
        self.search_scopes = []
        self.delivery = DeliverySet(self.context)
        self.delivery.skill_defined_scope = True
        self.delivery.facts_first = config(version).get('record_reading_contract') == CONTRACT
        schema = version.get('input_schema') or loads_json(version.get('input_schema_json'), {})
        self.plan = validate_plan(config(version).get('material_plan') or default_plan(), schema)
        # The old arithmetic/scope consumer includes professional screening.
        # New skills use explicit source-bound arithmetic below instead.
        self.plan['blocks'] = [b for b in self.plan['blocks'] if b['block'] != 'compute.medication_math']
        self.delivery.ledger_mode = self.plan['ledger_mode']
        self.budget = RunBudget(self.plan['limits'], started=loop_budget.started, clock=loop_budget.clock,
            estimate_policy=loop_budget.estimate_policy,
            payload_builder=lambda messages, tools, options: loop_budget.payload(
                messages, tools, {**self.llm_kwargs, **options}))
        if loop_budget.frozen_limits is not None:
            self.budget.limits.update(max_prompt_tokens=loop_budget.max_input, max_total_prompt_tokens=loop_budget.max_total_input, max_run_seconds=loop_budget.max_seconds,
                stop_supplement_seconds=max(0,loop_budget.max_seconds-loop_budget.reserve_seconds))
        else:
            for key in ('max_prompt_tokens', 'max_total_prompt_tokens', 'max_run_seconds', 'stop_supplement_seconds'):
                self.plan['limits'][key] = self.budget.limits[key]
        loop_budget.max_input = min(loop_budget.max_input, self.budget.limits['max_prompt_tokens'])
        self.budget.limits['max_prompt_tokens'] = loop_budget.max_input
        loop_budget.max_seconds = min(loop_budget.max_seconds, self.budget.limits['max_run_seconds'])
        loop_budget.reserve_seconds = min(loop_budget.reserve_seconds, loop_budget.max_seconds)
        loop_budget.max_total_input = self.budget.limits['max_total_prompt_tokens']
        if self.plan['ledger_mode'] == 'not_applicable':
            # Limits an author lowered below the defaults are kept.
            for key in ('max_outer_model_attempts', 'max_model_attempts_total'):
                if self.budget.limits[key] == LIMITS[key]:
                    self.budget.limits[key] = UNLEDGERED_MODEL_ATTEMPTS
        # The old five-attempt envelope included a separate planning/report
        # protocol. Here navigation and every continuation use this same loop.
        loop_budget.max_attempts = min(self.budget.limits['max_model_attempts_total'],
            max(8, self.budget.limits['max_outer_model_attempts']))
        declared = (config(version).get('material_plan') or {}).get('limits') or {}
        constraints = [dict(key=key, value=self.budget.limits[key],
            source='skill_declared' if declared.get(key) == self.budget.limits[key] else 'platform_default')
            for key in ('max_model_attempts_total', 'max_outer_model_attempts')]
        binding_source = ('skill_declared' if any(c['source'] == 'skill_declared'
            and c['value'] == loop_budget.max_attempts for c in constraints) else 'platform_default')
        loop_budget.limit_provenance['max_attempts'] = dict(source=binding_source,
            origin=binding_source, constraints=constraints + [dict(key='outer_attempt_floor',value=8,source='platform_default')])
        self.preparation = Preparation(self.dispatch, self.budget, self.delivery,
            profiles=self.plan.get('profiles'), available_tools=set(tool_set.executors), cancelled=cancelled)
        self.preparation.sent_originals = self.delivery.facts_first
        # A run declaring deliver_originals sends prepared original rows grouped
        # by page (compact_view); host state keeps the full form.
        self.compact_view = None
        if self.delivery.facts_first and any(b['block'] == 'record.original_pages'
                and (b.get('params') or {}).get('deliver_originals') is True for b in self.plan['blocks']):
            from app.services.material_blocks.compact_view import CompactView, packet
            self.compact_view = CompactView(self.steps)
            self.preparation.packet_view = packet
            loop_budget.message_view = self.compact_view.messages
        self.tool_set = tool_set
        self.supplement_files = supplements.frozen_inputs(conn, run_id)
        inputs = version.get('material_inputs') or {}
        self.input_mode, self.large_ledger, self.withheld_materials = 'fast', False, []
        self.document_navigation = None
        with material_connection_scope(conn, cancelled):
            if self.plan['ledger_mode'] == 'medication_entries':
                from app.services.material_blocks import medication_batches
                # Freeze the whole ledger before any original read. Same rule as
                # the planned path: two original locations per entry would spend
                # the prefetch response window and starve the other blocks.
                medication_batches.enumerate_medications(self.preparation)
                self.large_ledger = (len(self.delivery.expected) > medication_batches.ENTRY_TARGET and
                    2 * len(self.delivery.expected) + self.budget.responses > self.budget.limits['max_prefetch_responses'])
                if self.large_ledger:
                    self.input_mode = 'catalogue'
                    self.preparation.defer_medication_evidence = True
            self.materials = prepare_materials(self.plan, inputs, self.preparation)
            from app.services.material_blocks.run_budget import BudgetExceeded
            try:
                self.record_overview = self.preparation.record_overview()
            except BudgetExceeded as exc:
                self.record_overview = None
                self.steps.append(dict(step='record_overview_unavailable', reason=str(exc)))
            for packet in supplements.prepare(conn, run_id, self.budget, files=self.supplement_files):
                self.delivery.supplements.prepare(packet)
                self.materials.append(supplements.model_packet(packet))
            if conn is not None and self.delivery.expected:
                from app.services.material_blocks.label_catalog import freeze
                freeze(conn, run_id, context['user_id'], list(self.delivery.expected.values()))
        from app.services.material_blocks.record_index import catalogue, rows
        self.index_snapshot = deepcopy(self.index_objects())
        # Declared runs (compact_view): page rows name their locator, not a
        # page_ hash the model could copy into a source_ref.
        self.page_args = self.compact_view is not None
        self._install_tools(search_navigation=True, read_ref=not self.page_args or any(
            'read_ref' in row['read_args'] for row in rows(self.index_snapshot, page_args=True)))
        self.record_index = catalogue(self.index_snapshot, page_args=self.page_args)
        self.record_index_pages = [self.record_index]
        if self.delivery.facts_first:
            self.record_index['cursor'] = 0
            # Fast path: deliver every bounded page in the first request.
            # Flattening pages into one catalogue bypasses INDEX_CHARS and
            # falsifies its paging metadata. The catalogue input keeps page 1.
            while self.input_mode == 'fast' and self.record_index_pages[-1].get('has_more'):
                cursor = self.record_index_pages[-1]['next_cursor']
                page = catalogue(self.index_snapshot, cursor=cursor, page_args=self.page_args)
                page['cursor'] = cursor
                self.record_index_pages.append(page)
        # Receipt excerpts are host state. Sending them beside a narrowed text
        # leaked the enclosing unread interval and duplicated the largest text.
        for material in self.materials:
            if material.get('attachment'):
                continue
            if self.delivery.facts_first:
                for item in material.get('items', []):
                    if item.pop('citation_eligible', None) is False:
                        item['fields_are_candidates'] = True
                    if item.get('record_refs'):
                        item['fact_reference_instruction'] = 'fact_id可直接提交；宿主按旁附的已交付原文核验，不必为了拼出处重复回读。'
            for original in material.get('originals', []) + material.get('items', []):
                if isinstance(original.get('source'), dict) and isinstance(original.get('text'), str):
                    original['source'].pop('excerpt', None)
                    if self.delivery.facts_first:
                        sent_original(original)
        supplement_reserve_tokens = min(12000, loop_budget.max_input // 4)
        self._choose_input_mode(prompt, user_input, supplement_reserve_tokens)
        first_packets = {m['attachment']: m for m in self.materials if m.get('attachment')}
        self.materials = select_materials(self.materials, prompt, user_input, tool_set.schemas, self.budget,
            reserve_tokens=supplement_reserve_tokens,
            facts_first=self.delivery.facts_first, extra=[dict(role='user', content=encoded(self.navigation()))],
            view=self.compact_view.messages if self.compact_view else None)
        for material in self.materials:
            first = first_packets.get(material.get('attachment'))
            if first and len(material['items']) < len(first['items']):
                source = self.delivery.supplements.prepared[first['items'][len(material['items'])]['source_ref']]
                frozen = next(f for f in self.supplement_files if f['file_id'] == source['file_id'])
                material['next_cursor'] = supplements.cursor_at(run_id, frozen, [], source['unit_index'], source['start'])
        if self.delivery.facts_first:
            from app.services.material_blocks.consistency import prepare_order_durations
            prepare_order_durations(self.materials)
            # Deduplicate only actual selected text. Subtract overlap without
            # bridging gaps or expanding any original receipt's coordinates.
            seen_ranges = {}
            for material in self.materials:
                unique = []
                for original in material.get('originals', []):
                    source = original['source']
                    base, end = source['start'], source['end']
                    intervals = [(base, end)]
                    previous = seen_ranges.setdefault(source['source_ref'], [])
                    for a, b in previous:
                        intervals = [(lo, hi) for lo, hi in intervals for lo, hi in
                            ((lo, min(hi, a)), (max(lo, b), hi)) if lo < hi]
                    for a, b in intervals:
                        fragment = deepcopy(original)
                        fragment['text'] = original['text'][a-base:b-base]
                        fragment['source'].update(start=a, end=b)
                        unique.append(fragment)
                        previous.append((a, b))
                material['originals'] = unique
                material['delivery'].update(payload_hash=hashlib.sha256(encoded(material).encode()).hexdigest(),
                    chars=len(encoded(material)))
        self._attach_pending_reads()
        if self.record_overview:
            messages = [dict(role='system', content=prompt), dict(role='user', content=user_input), self.message()]
            estimated = loop_budget.estimate_tokens(loop_budget.payload(messages, tool_set.schemas, self.llm_kwargs))
            # Choose the mode and all material first. Navigation alone uses the spare room.
            threshold = int(loop_budget.max_input * CATALOGUE_INPUT_RATIO)
            remaining = input_fragment_chars(threshold - estimated, loop_budget.estimate_policy) - 4
            if remaining > 0:
                self.document_navigation = project_document_navigation(self.record_overview.get('items', []), remaining)
                messages[-1] = self.message()
                if loop_budget.estimate_tokens(loop_budget.payload(messages, tool_set.schemas, self.llm_kwargs)) > threshold:
                    self.document_navigation = None
        self.steps.append(dict(step='record_initial_input_composition', input_mode=self.input_mode,
            prompt_chars=len(prompt), user_input_chars=len(user_input),
            tool_schema_chars=len(encoded(tool_set.schemas)),
            material_blocks=[dict(block_id=m['block_id'], chars=len(encoded(m))) for m in self.materials],
            catalogue_chars=sum(len(encoded(page)) for page in self.record_index_pages),
            catalogue_page_chars=[len(encoded(page)) for page in self.record_index_pages],
            catalogue_delivered_count=sum(len(page['items']) for page in self.record_index_pages),
            model_message_chars=len(self.message()['content']),
            **({'model_view_message_chars': len(self.compact_view.message(self.message())['content'])}
               if self.compact_view else {}),
            estimate_policy=loop_budget.estimate_policy))
        self.steps.append(dict(step='material_prefetch', execution_owner='python_skill_tool_loop',
            prepared_material_chars=len(self.message()['content']),
            resource_snapshot={k:context[k] for k in ('encounter_id', 'version_id', 'parse_run_id')},
            declaration_hash=hashlib.sha256(encoded(self.plan).encode()).hexdigest(),
            expected_entry_ids=list(self.delivery.expected), expected_complete=self.delivery.expected_complete,
            blocks=[dict(block_id=m['block_id'], coverage=m['coverage'],
                payload_hash=m['delivery']['payload_hash'], item_names=item_names(m)) for m in self.materials],
            withheld_blocks=[dict(block_id=m['block_id'], coverage=m['coverage']) for m in self.withheld_materials]))
        self.steps.append(dict(step='material_object_snapshot',
            resource_snapshot={k:context[k] for k in ('encounter_id','version_id','parse_run_id')},
            objects=deepcopy(list(self.preparation.enumerated_objects.values()))))
        self.sent_hashes = set()
        self.sent_tool_hashes = set()
        self.latest_original_tail = None
        # Declared runs: page locators the first sent packet delivered in full,
        # fixed when input_sent observes it; void once that packet is compacted.
        self.first_full_pages = None
        self.first_partial_pages = None
        # Once any original tool result leaves the model's view (evicted or
        # turned into a receipt), host delivery no longer means visible.
        self.original_results_reclaimed = False
        self.first_packet_compacted = False
        self.window_warned = set()
        self.pending = {}
        self.enumeration_pages = {}
        self._supplement_sources = []
        loop_budget.input_observer = self.input_sent
        loop_budget.message_compactor = self.compact_history
        loop_budget.output_observer = self.observe_output
        self.last_output_hash = None
        self.steps.append(dict(step='record_loop_budget', max_input=loop_budget.max_input,
            max_attempts=loop_budget.max_attempts, max_total_input=loop_budget.max_total_input,
            limit_sources=deepcopy(loop_budget.limit_provenance),
            supplement_reserve_tokens=supplement_reserve_tokens,
            record_search_page_size=20, record_search_response_chars=SEARCH_RESPONSE_CHARS,
            kb_search_content_chars=min(40000, loop_budget.max_input // 2),
            kb_search_budget_policy='up_to_10_x_4000_chars; quarter_request_tokens; shared_ranked_prefixes'))

    def _choose_input_mode(self, prompt, user_input, supplement_reserve_tokens):
        """Use half the per-call cap by default. Calibrated findings runs with
        frozen input and output limits may start fast below the reclaim trigger
        after reserving room for supplements.

        The catalogue input withholds only the medication block; a still too
        large request keeps only the counts and catalogue page 1. The frozen
        ledger never shrinks: unread entries finish as not_checked.
        """
        budget = self.loop_budget
        threshold = int(budget.max_input * CATALOGUE_INPUT_RATIO)
        fast_threshold = threshold
        if budget.estimate_policy == CAL3_ESTIMATE and self.findings_enabled \
                and budget.frozen_limits and budget.max_output is not None:
            fast_threshold = max(threshold,
                int(budget.max_input * RECORD_CONTEXT_WINDOW_TRIGGER_RATIO) - supplement_reserve_tokens)
        self.material_summary = self._material_summary()
        def first_request():
            return budget.estimate_tokens(budget.payload([dict(role='system', content=prompt),
                dict(role='user', content=user_input), self.message()], self.tool_set.schemas, self.llm_kwargs))
        estimates = {}
        if self.input_mode == 'fast':
            estimates['fast'] = first_request()
            if estimates['fast'] > fast_threshold:
                self.input_mode = 'catalogue'
        if self.input_mode != 'fast':
            self.record_index_pages = [self.record_index]
            self._withhold(lambda m: m['block_id'] == 'record.medications')
            estimates['catalogue'] = first_request()
            if estimates['catalogue'] > threshold:
                self.input_mode = 'summary'
                # Author-declared originals are never withheld whole: they are
                # trimmed from the tail below, and the rest stays readable.
                self._withhold(lambda m: not self._declared(m))
                estimates['summary'] = first_request()
                if estimates['summary'] > threshold and self._trim_declared(first_request, threshold):
                    estimates['declared_trimmed'] = first_request()
        self.steps.append(dict(step='record_input_mode', input_mode=self.input_mode,
            fast_threshold_tokens=fast_threshold, threshold_tokens=threshold,
            max_input=budget.max_input, estimated_tokens=estimates,
            large_ledger=self.large_ledger, ledger_entries=len(self.delivery.expected),
            withheld_blocks=[m['block_id'] for m in self.withheld_materials],
            estimate_policy=budget.estimate_policy))

    def _attach_pending_reads(self):
        """Name the read_original arguments of objects the first packet leaves
        unread. Navigation only: the platform reads nothing and delivery rules
        are unchanged. One entry per (page_no, unit_id); bounded overall."""
        probe = DeliverySet(self.context)
        probe.skill_defined_scope = True
        for material in self.materials:
            probe.receive('material', material)
        priority = {'record.procedures': 0, 'record.diagnoses': 1, 'record.basics': 2}
        seen, listed = set(), 0
        declared = getattr(self.preparation, 'declared_originals', {})
        # A declared page lists once, by its own locator, on its own packet.
        owned = {('record.original_pages', object_id) for entries in declared.values()
                 for entry in entries for object_id in entry['object_ids']}
        for material in sorted(self.materials, key=lambda m: priority.get(m['block_id'], 3)):
            reads, more = [], 0
            for entry in declared.get((material.get('delivery') or {}).get('material_id'), []):
                objects = [self.preparation.enumerated_objects[(material['block_id'], o)] for o in entry['object_ids']]
                delivered = all(self._object_delivered(o, probe) for o in objects)
                if entry['read'] and entry['complete'] and delivered:
                    continue
                if entry['read'] and entry.get('continuation') and delivered:
                    # Every row of the read packets went out: resume after them.
                    args = {'continuation': entry['continuation']}
                else:
                    args = {k: entry['location'][k] for k in ('page_no', 'unit_id', 'record_document_id', 'start_unit_id', 'end_unit_id')
                            if entry['location'].get(k) is not None}
                key = encoded(args)
                if key in seen:
                    continue
                seen.add(key)
                if listed < PENDING_READS_LIMIT:
                    reads.append(args); listed += 1
                else:
                    more += 1
            for obj in self.preparation.enumerated_objects.values():
                if (obj['block_id'], obj['object_id']) in owned:
                    continue
                if obj['block_id'] != material['block_id'] or self._object_delivered(obj, probe):
                    continue
                locations = obj.get('locations', [])
                for loc in locations if self.DELIVERY_LOCATIONS is None else locations[:self.DELIVERY_LOCATIONS]:
                    args = {k: loc[k] for k in ('page_no', 'unit_id', 'record_document_id') if loc.get(k) is not None}
                    key = encoded(args)
                    # Navigation uses the same unit/document coverage check.
                    if key in seen or not self._location_readable(loc) or self._location_delivered(loc, probe):
                        continue
                    seen.add(key)
                    if listed < PENDING_READS_LIMIT:
                        reads.append(args); listed += 1
                    else:
                        more += 1
            if reads or more:
                material['coverage']['pending_reads'] = reads
                if more:
                    material['coverage']['pending_reads_more'] = more
                material['delivery'].update(payload_hash=hashlib.sha256(encoded(material).encode()).hexdigest(),
                    chars=len(encoded(material)))

    def _declared(self, material):
        return (material.get('delivery') or {}).get('material_id') in getattr(self.preparation, 'declared_originals', {})

    def _trim_declared(self, first_request, threshold):
        """Drop the tail of declared original packets, last declaration first,
        until the first request fits. Dropped text keeps a first_input_budget
        gap and is listed as pending reads by its page locator."""
        trimmed = False
        for material in reversed([m for m in self.materials if self._declared(m)]):
            if first_request() <= threshold:
                break
            items = material['items']
            # Size the search with the gap it will carry.
            material['gaps'] = [g for g in material['gaps'] if g.get('code') != FIRST_INPUT_GAP] + [
                dict(code=FIRST_INPUT_GAP, count=len(items))]
            low, high = 0, len(items)
            while low < high:
                middle = (low + high + 1) // 2
                material['items'] = items[:middle]
                if first_request() <= threshold:
                    low = middle
                else:
                    high = middle - 1
            material['items'] = items[:low]
            removed = len(items) - low
            if not removed:
                material['gaps'].pop()
                continue
            trimmed = True
            material['gaps'][-1]['count'] = removed
            material['coverage']['delivered_count'] = max(0, material['coverage']['delivered_count'] - removed)
            material['coverage']['pending_count'] += removed
            material.update(status='partial', has_more=True, source_refs=[])
            material['delivery'].update(payload_hash=hashlib.sha256(encoded(material).encode()).hexdigest(),
                chars=len(encoded(material)))
        return trimmed

    def _withhold(self, predicate):
        kept = []
        for material in self.materials:
            (self.withheld_materials if predicate(material) else kept).append(material)
        self.materials = kept

    def _material_summary(self):
        """Counts for navigation only; never evidence or a coverage claim."""
        from collections import Counter
        from app.services.material_blocks.registry import BLOCKS
        objects = [*self.preparation.enumerated_objects.values(), *self.preparation.navigation_pages.values()]
        summary = dict(citation_eligible=False, categories=[
            dict(block=block, label=getattr(BLOCKS.get(block), 'label', block), count=count)
            for block, count in Counter(o['block_id'] for o in objects).items()])
        if self.plan['ledger_mode'] == 'medication_entries':
            rows = self.preparation.medication_rows or []
            listing = rows[0][1] if rows else {}
            summary['medications'] = medication_summary(listing, self.delivery, listing.get('status'))
        return summary

    def system_prompt(self, prompt):
        """The fast-path call target does not hold when rows are fetched on demand."""
        if self.input_mode == 'fast':
            return prompt
        return prompt.replace(FAST_CALL_TARGET, CATALOGUE_CALL_TARGET)

    def observe_output(self, response, *, phase='report', max_tokens=None):
        raw = str(response.get('raw_content', response.get('content')) or '')
        self.last_output_hash = hashlib.sha256(str(response.get('content') or '').encode()).hexdigest()
        # Only a reply the model ended itself may have its final brace closed.
        self.delivery.output_finish_reason = response.get('finish_reason')
        self.steps.append(dict(step='patient_record_final_model_output', phase=phase,
            **({} if getattr(self, 'supplement_files', ()) else {'raw_output': raw[:12000]}),
            raw_output_chars=len(raw), raw_output_hash=hashlib.sha256(raw.encode()).hexdigest(),
            trace_truncated=len(raw) > 12000, finish_reason=response.get('finish_reason'),
            max_tokens=max_tokens, usage=response.get('usage'), empty_output=not raw.strip()))

    def compact_history(self, messages, tools, kwargs, force=False):
        if self.findings_enabled:
            self._compact_consumed_catalogue_pages(messages)
            self._apply_context_window(messages, tools, kwargs, force=force)
            return
        budget = self.loop_budget
        original_payload = budget.payload(messages, tools, kwargs)
        before = budget.estimate_tokens(original_payload)
        if not force and before < budget.max_input * INPUT_PRESSURE:
            return
        previous = budget.last_request
        shape = _request_shape(original_payload)
        count = 0
        candidates = deepcopy(messages)
        compacted_hashes = set()
        # Findings are working memory, not original-text deliveries. Keep the
        # latest successful snapshot intact, including its verified quotes.
        finding_indexes = []
        for index, message in enumerate(candidates):
            if message.get('role') != 'tool': continue
            try: payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError): continue
            if isinstance(payload, dict) and payload.get('tool') == 'record_finding' and payload.get('ok') is True:
                finding_indexes.append(index)
        def original_source(value):
            return (isinstance(value, dict) and value.get('source_ref')
                    and type(value.get('start')) is int and type(value.get('end')) is int)
        def collect_refs(value):
            if original_source(value):
                return [dict(source_ref=value['source_ref'], page_no=value.get('page_no'),
                    **({'unit_id':value['unit_id']} if value.get('unit_id') is not None else {}),
                    start=value['start'], end=value['end'])]
            children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
            return [ref for child in children for ref in collect_refs(child)]
        def compact(value):
            if isinstance(value, list): return [compact(v) for v in value]
            if not isinstance(value, dict): return value
            result = {k:compact(v) for k,v in value.items()}
            source = value.get('source', value)
            if (isinstance(source, dict) and source.get('source_ref')
                    and type(source.get('start')) is int and type(source.get('end')) is int):
                for key in ('text', 'excerpt', 'content'):
                    text = value.get(key)
                    if not isinstance(text, str): continue
                    result.pop(key)
                    result['previously_delivered_original'] = dict(source_ref=source['source_ref'],
                        start=source['start'], end=source['end'], page_no=source.get('page_no'),
                        **({'unit_id':source['unit_id']} if source.get('unit_id') is not None else {}),
                        chars=len(text),
                        text_hash=hashlib.sha256(text.encode()).hexdigest(),
                        notice='此前已交付完整原文，需要原文措辞时按 source_ref 补读，不可凭记忆写原文')
            # Search is navigation, never patient evidence. Preserve locations.
            if isinstance(value.get('snippet'), str):
                result['snippet'] = value['snippet'][:160]
            return result
        for index, message in enumerate(candidates):
            if message.get('role') not in ('user','tool'): continue
            try: payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError): continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            # Never compress before the observer has seen the original request.
            if digest not in self.sent_hashes: continue
            # A re-read may return identical JSON under a new tool_call_id.
            # Content delivery alone does not mean this fresh response was sent.
            if previous is not None and shape[index+1:index+2] != previous[0][index+1:index+2]:
                continue
            # Short physical units carry large evidence metadata. Replacing
            # each item AND its source recursively can grow a page read.
            # Search remains navigation and retains its snippet handling.
            record_original = (message.get('role') == 'tool' and isinstance(payload, dict)
                and (payload.get('source_kind') == 'record' or (
                    self.pending.get(digest) != 'patient_record_search'
                    and any(isinstance(item, dict) and original_source(item.get('source'))
                            for item in payload.get('items', [])))))
            if isinstance(payload, dict) and payload.get('tool') == 'record_finding':
                if not finding_indexes or index == finding_indexes[-1] or payload.get('ok') is not True:
                    continue
                reduced = dict(ok=True, tool='record_finding', notice='见最新发现清单')
            elif record_original:
                reduced = dict(ok=True, compacted='previously_delivered_original',
                    notice='此前已交付原文，需要原文措辞时按 source_ref 补读。',
                    refs=collect_refs(payload))
                if payload.get('continuation') is not None:
                    reduced['continuation'] = payload['continuation']
            else:
                reduced = compact(payload)
            reduced_content = encoded(reduced)
            # A large saving elsewhere must not hide growth in this message,
            # measured as sent (the model view, when one is installed).
            sent_chars = lambda content: len(budget.view([dict(message, content=content)])[0]['content'])
            if reduced != payload and sent_chars(reduced_content) < sent_chars(message['content']):
                message['content'] = reduced_content
                compacted_hashes.add(hashlib.sha256(reduced_content.encode()).hexdigest())
                count += 1
        if count:
            after = budget.estimate_tokens(budget.payload(candidates, tools, kwargs))
            frees_capacity = before - after >= before * HISTORY_MIN_SAVINGS_RATIO
            necessary = (after < before and before + budget.admission_tokens(original_payload) > budget.max_input
                         and after <= budget.max_input)
            if frees_capacity or necessary:
                for original, candidate in zip(messages, candidates):
                    if original != candidate:
                        packet = loads_json(original.get('content'), None) if original.get('role') == 'user' else None
                        if isinstance(packet, dict) and 'prepared_materials' in packet:
                            # Its rows are now receipts: whole-page re-reads return text again.
                            self.first_packet_compacted = True
                        if original.get('role') == 'tool' and _source_refs(original.get('content')):
                            self.original_results_reclaimed = True
                        original['content'] = candidate['content']
                # Receipts are smaller views of an existing delivery, not new
                # deliveries. input_sent must never activate them again.
                self.sent_hashes.update(compacted_hashes)
            else:
                count = 0
        # Only after shrinking already delivered patient history may references
        # be reduced. Fit the serialized request (metadata/schemas included),
        # rather than treat a character allowance as transport admission.
        # Finalize appends a host instruction after this callback; leave room.
        target_tokens = max(1, self.loop_budget.max_input - (512 if force else 0))
        for message in messages:
            if self.loop_budget.estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)) <= target_tokens:
                break
            if message.get('role') != 'tool': continue
            try: payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError): continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            if self.pending.get(digest) != 'search_skill_kb': continue
            if not payload.get('results'): continue
            from app.services.tool_runtime.kb_delivery import delivered_text
            chars = sum(len(delivered_text(hit)) for hit in payload['results'])
            # Measure the full serialized request, including per-hit metadata
            # and truncation notices. Subtracting a rough token deficit can
            # wrongly discard every hit when ten short prefixes still fit.
            original = payload
            payload = deepcopy(original)
            bound_kb_results(payload, 0)
            best = encoded(payload)
            low, high = 1, chars
            while low <= high:
                middle = (low + high) // 2
                candidate = deepcopy(original)
                bound_kb_results(candidate, middle)
                message['content'] = encoded(candidate)
                if self.loop_budget.estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)) <= target_tokens:
                    payload, best = candidate, message['content']
                    low = middle + 1
                else:
                    high = middle - 1
            message['content'] = best
            chars = payload['content_char_budget']
            reduced_digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            self.pending[reduced_digest] = 'search_skill_kb'
            if digest in self.sent_hashes:
                # A smaller historical view cannot revoke original delivery.
                self.sent_hashes.add(reduced_digest)
            self.steps.append(dict(step='record_kb_input_budget',
                payload_hash=reduced_digest, model_visible_count=len(payload['results']),
                content_char_budget=chars, previously_delivered=digest in self.sent_hashes))
            count += 1
        if count:
            self.steps.append(dict(step='record_context_compaction', messages=count,
                input_tokens_before=before,
                input_tokens_after=self.loop_budget.estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)),
                evidence_policy='previously_delivered_only; source_receipts; host_originals_unchanged'))

    def _compact_consumed_catalogue_pages(self, messages):
        # Only shrink an already-sent navigation page after its successor was
        # returned. Keep the call arguments and row IDs so it can be revisited.
        name = 'patient_record_list_records'
        calls, pages = {}, {}
        count = saved_chars = 0
        for message in messages:
            if message.get('role') == 'assistant':
                for call in message.get('tool_calls') or []:
                    function = call.get('function') or {}
                    if function.get('name') == name:
                        args = loads_json(function.get('arguments'), None)
                        if isinstance(args, dict):
                            calls[call.get('id')] = args
                continue
            if message.get('role') != 'tool' or (args := calls.get(message.get('tool_call_id'))) is None:
                continue
            payload = loads_json(message.get('content'), None)
            if (not isinstance(payload, dict) or payload.get('tool') != name or payload.get('ok') is not True
                    or payload.get('status') != 'complete' or type(payload.get('page')) is not int):
                continue
            filters = encoded(sorted((k, v) for k, v in args.items() if k != 'cursor'))
            previous = pages.pop((filters, encoded(args.get('cursor', 0)), payload['page'] - 1), None)
            if previous is not None:
                prior, rows = previous
                content = encoded(dict(tool=name, ok=True, status='complete',
                    page=payload['page'] - 1, items=rows, citation_eligible=False,
                    notice='已翻过此目录页。保留条目编号和页号；如需完整目录行，可用原参数再读此页。'))
                if len(content) < len(prior['content']):
                    saved_chars += len(prior['content']) - len(content)
                    prior['content'] = content
                    count += 1
            items, cursor = payload.get('items'), payload.get('next_cursor')
            if (payload.get('has_more') is True and cursor is not None and isinstance(items, list) and items
                    and all(isinstance(row, dict) and row.get('citation_eligible') is False and row.get('fact_id')
                            for row in items)
                    and not _source_refs(message.get('content'))
                    and hashlib.sha256(encoded(message).encode()).hexdigest() in self.sent_tool_hashes):
                rows = [{key: row[key] for key in ('fact_id', 'pages') if key in row} for row in items]
                pages[(filters, encoded(cursor), payload['page'])] = message, rows
        if count:
            self.steps.append(dict(step='record_catalogue_history_compaction', pages=count, saved_chars=saved_chars))

    def _apply_context_window(self, messages, tools, kwargs, force=False):
        budget = self.loop_budget
        size = lambda: budget.estimate_tokens(budget.payload(messages, tools, kwargs))
        before = size()
        if not force and before < budget.max_input * RECORD_CONTEXT_WINDOW_TRIGGER_RATIO:
            return
        # Finalize adds its host instruction after this callback (existing 512).
        target = (max(1, budget.max_input - 512) if force
                  else int(budget.max_input * RECORD_CONTEXT_WINDOW_TARGET_RATIO))
        calls = {call.get('id'): call.get('function', {})
                 for message in messages if message.get('role') == 'assistant'
                 for call in message.get('tool_calls') or []}
        cited = {f.get('source_ref') for f in self.findings.values()}
        results, latest_finding = {}, None
        navigation, recorded, unrecorded = [], [], []
        for index, message in enumerate(messages):
            if message.get('role') != 'tool':
                continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                payload = None
            if isinstance(payload, dict) and payload.get('tool') == 'record_finding' and payload.get('ok') is True:
                latest_finding = index
            function = calls.get(message.get('tool_call_id'), {})
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            name = (function.get('name') or message.get('name')
                    or (payload.get('tool') if isinstance(payload, dict) else None)
                    or self.pending.get(digest) or 'tool')
            results[index] = (name, function)
            # Include the call ID: an identical new read has not yet been seen.
            if (hashlib.sha256(encoded(message).encode()).hexdigest() not in self.sent_tool_hashes
                    or RECORD_CONTEXT_WINDOW_NOTICE in (message.get('content') or '')):
                continue
            if name not in ORIGINAL_TOOLS:
                navigation.append(index)
            elif cited & set(_source_refs(message.get('content'))):
                recorded.append(index)
            else:
                unrecorded.append(index)

        evicted = shortened = 0
        arguments_stub = encoded(dict(notice=RECORD_CONTEXT_WINDOW_NOTICE))

        def evict(index):
            nonlocal evicted, shortened
            name, function = results[index]
            message = messages[index]
            if index != latest_finding:
                # Guideline ids are not kept in the findings snapshot; keep them
                # (no text) so an evicted search can still be cited as basis.
                basis = _basis_ref_stubs(message.get('content')) if name in KB_TOOLS else []
                stub = encoded(dict(tool=name, notice=RECORD_CONTEXT_WINDOW_NOTICE,
                    **({'basis_refs': basis} if basis else {})))
                if message.get('content') != stub and name in ORIGINAL_TOOLS and _source_refs(message.get('content')):
                    self.original_results_reclaimed = True
                if message.get('content') != stub:
                    message['content'] = stub
                    evicted += 1
            # Completed finding arguments duplicate the snapshot. Never rewrite
            # a pending call, assistant text, IDs, or provider reasoning fields.
            arguments = function.get('arguments')
            if (name == 'record_finding' and isinstance(arguments, str)
                    and budget.estimate_tokens(arguments) - budget.estimate_tokens('') + 1 > RECORD_FINDING_ARGUMENT_STUB_MIN_TOKENS):
                function['arguments'] = arguments_stub
                shortened += 1
            self.sent_tool_hashes.add(hashlib.sha256(encoded(message).encode()).hexdigest())

        def reclaim(indexes):
            for index in indexes:
                if size() <= target:
                    return
                evict(index)

        # Cheapest to redo first; record text the findings already hold next.
        reclaim(navigation)
        reclaim(recorded)
        warned = [i for i in unrecorded if messages[i].get('tool_call_id') in self.window_warned]
        reclaim(warned)
        rest = [i for i in unrecorded if i not in warned]
        warning = []
        if size() > target and rest:
            if force or size() > budget.max_input * RECORD_CONTEXT_WINDOW_HARD_RATIO \
                    or messages[-1].get('role') != 'tool':
                reclaim(rest)
            else:
                # One round to record what is still needed before the text goes.
                excess = size() - target
                for index in rest:
                    if excess <= 0:
                        break
                    self.window_warned.add(messages[index].get('tool_call_id'))
                    warning.extend(r for r in _source_refs(messages[index].get('content')) if r not in warning)
                    excess -= budget.estimate_tokens(messages[index]) - budget.estimate_tokens('') + 1
                messages.append(dict(role='user', content=RECORD_CONTEXT_WINDOW_WARNING.format(
                    refs='、'.join(warning) or '较早的原文')))
        if evicted or shortened or warning:
            self.steps.append(dict(step='record_context_window', evicted_results=evicted,
                compacted_finding_calls=shortened, warned_refs=len(warning), target_tokens=target,
                input_tokens_before=before, input_tokens_after=size()))

    def dispatch(self, name, args):
        if self.cancelled():
            raise HTTPException(409, 'PATIENT_RECORD_RUN_CANCELLED')
        args = dict(args)
        if name == 'patient_record_search':
            args['page_size'] = min(args.get('page_size', 20), 20)
        if name == 'patient_record_read_original' and 'read_ref' in args:
            read_ref = args.pop('read_ref')
            objects = [o for o in self.index_objects() if o['object_id'] == read_ref]
            if not objects:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_REF_UNKNOWN'))
            if args:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_REF_EXCLUSIVE'))
            locations = objects[0].get('locations') or []
            if not locations:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_LOCATION_MISSING'))
            args = {k:v for k,v in locations[0].items() if k in ('page_no','unit_id','record_document_id')}
        if name == 'patient_record_read_original':
            suppressed = self._first_packet_page(args)
            if suppressed is not None:
                return suppressed
        from app.services.patient_record_slim_tools import SEARCH_FIRST_PAGE_OBSERVER
        search_scan = []
        def observe(match_count, items, unfinished):
            search_scan.append((match_count, items, unfinished))
        token = OUTPUT_LIMITS.set({'patient_record_search': SEARCH_RESPONSE_CHARS})
        observer_token = SEARCH_FIRST_PAGE_OBSERVER.set(observe if name == 'patient_record_search' and args.get('cursor', 0) == 0 else None)
        try:
            with material_connection_scope(self.conn, self.cancelled):
                result = self.tool_set.dispatch(name, args)
        except Exception as exc:
            from app.services.tool_runtime.bound_document_input import correctable_record_error
            fixable = correctable_record_error(self, name, args, exc)
            if fixable is None:
                raise
            return fixable
        finally:
            SEARCH_FIRST_PAGE_OBSERVER.reset(observer_token)
            OUTPUT_LIMITS.reset(token)
        payload = result.payload
        record_payload = payload.get('source_kind') == 'record'
        if (name in READ_TOOLS or record_payload) and payload.get('ok') is True:
            if any(payload.get(k) != self.context[k] for k in
                   ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')):
                raise HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')
            if name == 'patient_record_search':
                words = args.get('keywords')
                self.search_scopes.append(dict(
                    document_types=list(args.get('document_types') or []),
                    record_document_ids=list(args.get('record_document_ids') or []),
                    status=payload.get('status'), keywords=words))
                if not args.get('document_types') and not args.get('record_document_ids') and payload.get('status') == 'complete':
                    self.searched += [w.strip() for w in (words if isinstance(words, list) else re.split(r'[\s,，、;；]+', str(words or '')))
                                  if isinstance(w, str) and len(w.strip()) >= 2]
        if (name in READ_TOOLS or record_payload) and payload.get('ok') is False:
            # Source/authority failures are fatal, not model-repairable gaps.
            raise HTTPException(409, str(payload.get('error_code') or payload.get('error') or 'PATIENT_RECORD_READ_REJECTED'))
        if not record_payload and name in ('search_skill_kb', 'read_skill_kb_section') and self.conn is not None and self.registry is not None and payload.get('ok') is True:
            from app.services.material_blocks.label_sections import LabelReader
            # Semantic title/name matching cannot qualify a product label.
            hits = payload.get('results', [])
            payload['results'] = LabelReader(self.conn, self.run_id, self.context['user_id'], self.registry).general_references(hits)
            if len(payload['results']) != len(hits):
                payload['identity_gap'] = 'reference_identity_not_eligible'
                payload['reference_identity_excluded_count'] = len(hits) - len(payload['results'])
            if name == 'search_skill_kb':
                # Ordinary search allows 10 x 4000 chars. Reserve a quarter of
                # the calibrated request tokens here, with ranked fair sharing.
                bound_kb_results(payload, min(40000, max(1, self.loop_budget.max_input // 2)))
            payload['total'] = len(payload['results'])
            payload['model_visible_count'] = len(payload['results'])
        if self.delivery.facts_first and getattr(self, 'sent_hashes', None) and payload.get('ok') is True:
            payload['report_instruction'] = ('补充已返回；结合默认事实与已有指南集中完成宿主报告。'
                + ORIGINAL_REREAD_INSTRUCTION +
                '缺少实际给药/资料时保留该项人工缺口。'
                'facts用fact_id；ledger每行含该药fact_ids/basis_refs；所有分析引用都列出，不输出无来源算术硬结论。')
        if search_scan and payload.get('ok') is True and payload.get('page') == 1 and payload.get('has_more'):
            # Budget the model's repeated-call shape, including a new notice key
            # when search metadata was paged away from the first response.
            repeated = dict(payload, notice=(str(payload.get('notice') or '') + REPEATED_RESULT_NOTICE).strip())
            dispatch = getattr(self.tool_set, 'dispatch_context', None)
            decision = getattr(dispatch, 'decision_session', None)
            if decision is not None and decision.collection.active:
                repeated['decision_observation_id'] = decision.collection.next_observation_id().ljust(len('decision_read_000'), '0')
            remaining = SEARCH_RESPONSE_CHARS - size(repeated)
            hit_pages = _search_hit_pages(*search_scan[-1], remaining)
            if hit_pages is not None:
                payload['hit_pages'] = hit_pages
        return result

    def _first_packet_page(self, args):
        """A whole-page read of a page the first sent packet carried in full,
        while that packet is still in the model's view, returns a short notice
        instead of the page again. Delivery and citation checks are unchanged:
        the page's rows were activated when the first packet was sent."""
        pages = getattr(self, 'first_full_pages', None)
        partial = getattr(self, 'first_partial_pages', None) or {}
        if not (pages or partial) or getattr(self, 'first_packet_compacted', False):
            return None
        locator = {k: v for k, v in args.items() if not (k == 'representation' and v == 'full_text')}
        if set(locator) not in ({'page_no'}, {'record_document_id'}):
            return None
        value = next(iter(locator.values()))
        if not ((type(value) is int and value > 0) or (isinstance(value, str) and value)):
            return None
        location, reason, notice = (pages or {}).get(encoded(locator)), 'first_packet_complete', REREAD_SUPPRESSED_NOTICE
        if location is None and encoded(locator) in partial:
            if getattr(self, 'original_results_reclaimed', False):
                # Tail rows may have been delivered only by a result now out of view.
                return None
            entry = partial[encoded(locator)]
            tail = self._unsent_tail(entry)
            if tail is False:
                return None
            if tail is not None:
                return tail
            location, reason, notice = entry['location'], 'all_rows_delivered', REREAD_DELIVERED_NOTICE
        if location is None:
            return None
        where = (f"页 {location['page_no']}" if 'page_no' in location
                 else f"文书 record_document_id={location['record_document_id']}")
        receipt = dict(location, reason=reason)
        self.steps.append(dict(step='reread_suppressed', **receipt))
        return ToolDispatchResult(dict(ok=True, reread_suppressed=receipt, citation_eligible=False,
                                       notice=notice.format(where=where)))

    def _unsent_tail(self, entry):
        """Whole-page re-read of a page the first packet sent only in part: read
        on from the first packet's continuation through the ordinary read path
        (receipts, delivery on send) and return the first packet still holding
        rows the host has not delivered. None once every row is delivered."""
        continuation, skipped = entry['continuation'], 0
        while continuation and skipped < REREAD_TAIL_MAX_PACKETS:
            try:
                payload = self.dispatch('patient_record_read_original', {'continuation': continuation}).payload
            except HTTPException:
                # A tail the store no longer resolves reads the page as before.
                return False
            if payload.get('ok') is not True:
                return False
            if not self._payload_delivered(payload):
                receipt = dict(entry['location'], reason='first_packet_partial', first_packet_rows=entry['rows'],
                               skipped_packets=skipped)
                self.steps.append(dict(step='reread_redirected', **receipt))
                payload = dict(payload, reread_redirected=receipt,
                               first_packet_notice=REREAD_TAIL_NOTICE.format(rows=entry['rows']))
                return ToolDispatchResult(payload)
            continuation = payload.get('continuation') if payload.get('has_more') else None
            skipped += 1
        return None if not continuation else False

    def _payload_delivered(self, payload):
        """Every row of a read payload already lies in host-delivered ranges
        (by unit coordinates: a new read issues new source_refs)."""
        from app.services.patient_record_slim_tools import full_source
        items = [i for i in payload.get('items') or [] if isinstance(i.get('source'), dict)]
        if not items:
            return True
        for item in items:
            source = full_source(payload, item['source'])
            loc = {k: source[k] for k in ('page_no', 'unit_id', 'start', 'end', 'version_id', 'parse_run_id', 'locator', 'source_kind')
                   if source.get(k) is not None}
            if not self._location_delivered(loc):
                return False
        return True

    def _first_full_pages(self):
        """Declared page locators the first packet delivered in full, and those
        it delivered up to a continuation, judged on the host delivery record
        at the moment it was sent."""
        pages, partial = {}, {}
        for material in self.materials:
            for entry in self.preparation.declared_originals.get((material.get('delivery') or {}).get('material_id'), []):
                objects = [self.preparation.enumerated_objects[(material['block_id'], o)] for o in entry['object_ids']]
                if not (entry['read'] and objects and all(self._object_delivered(o) for o in objects)):
                    continue
                if entry['complete']:
                    pages[encoded(entry['location'])] = dict(entry['location'])
                elif entry.get('continuation'):
                    partial[encoded(entry['location'])] = dict(location=dict(entry['location']),
                        continuation=entry['continuation'], rows=len(objects))
        return pages, partial

    def navigation(self):
        from app.services.material_blocks import supplements
        result = dict(record_index=self.record_index,
            **supplements.navigation(self.run_id, self.supplement_files))
        if getattr(self, 'record_overview', None) is not None:
            result['record_overview'] = dict(citation_eligible=False,
                **{k:self.record_overview[k] for k in ('total', 'document_type_counts') if k in self.record_overview},
                instruction='以上计数是整份病历的文书规模，下面的目录及预选页仅是导航入口，不代表全部病历。'
                    '快照文书用 record_document_id 读取；PDF 用 page_no 按页读取，也可直接使用目录项的 read_args。')
            if self.document_navigation:
                result['record_overview']['document_navigation'] = self.document_navigation
        if self.input_mode != 'fast':
            result['material_summary'] = self.material_summary
        if len(self.record_index_pages) > 1:
            result['record_index_continuations'] = self.record_index_pages[1:]
            result['record_index_delivery'] = '目录所有分页已随本消息完整交付；各页has_more/next_cursor描述分页边界，不必重复取目录。目录仅导航，不能当证据。'
        return result

    def original_read_count(self):
        # Reference attachments and KB text share the delivery ranges map but
        # cannot satisfy a request to read the bound record's original text.
        references = set(self.delivery.kb_content) | set(self.delivery.supplement_receipts)
        return sum(any(b > a for a, b in ranges) for ref, ranges in self.delivery.ranges.items()
            if ref not in references)

    def message(self):
        if self.input_mode == 'fast':
            instruction = FAST_INSTRUCTION
        elif self.input_mode == 'catalogue':
            instruction = CATALOGUE_INSTRUCTION.format(materials='及非用药默认材料', fetch='')
        else:
            instruction = CATALOGUE_INSTRUCTION.format(materials='', fetch=(
                '基本信息、诊断、手术、检验等默认材料也未随本消息交付，用 patient_record_list_records 按类别分页取用；'))
        if self.findings_enabled:
            instruction += FINDING_INSTRUCTION
        if any(m['coverage'].get('pending_reads') or m['coverage'].get('pending_reads_more') for m in self.materials):
            instruction += PENDING_READS_INSTRUCTION
        if getattr(self, 'page_args', False):
            instruction = instruction.replace('按read_ref补读', '按目录 read_args 补读').replace('目录 read_ref', '目录 read_args')
        return dict(role='user', content=encoded(dict(prepared_materials=self.materials,
            **self.navigation(), instruction=instruction)))

    def _install_tools(self, *, search_navigation=False, read_ref=True):
        from app.services.material_blocks import supplements
        for schema in self.tool_set.schemas:
            if schema['function']['name'] == 'patient_record_read_original' and read_ref:
                parameters = schema['function']['parameters']
                parameters['properties']['read_ref'] = dict(type='string', description='冻结目录中的 read_ref；仅导航，读取原文后才可引用。不可与其他参数混用。')
                # The base tool already accepts alternative locator forms.
                if 'anyOf' in parameters:
                    parameters['anyOf'].append(dict(required=['read_ref']))
            if schema['function']['name'] == 'patient_record_search':
                properties = schema['function']['parameters']['properties']
                if 'page_size' in properties: properties['page_size']['default'] = 20
                # Keep the schema's character budget unchanged so mode and material selection stay identical.
                description = (' 每页≤20条、4000字；hit_pages用page_no读，或保持筛选翻next_cursor；不可引用。'
                    if search_navigation else ' 本次每页最多20条、4000字符；has_more=true时保持筛选翻next_cursor，候选不能引用。')
                schema['function']['description'] = schema['function'].get('description', '') + description
        tools = [
            ('prepare_record_materials', '读取冻结材料对象目录及未交付对象的位置；不产生判断，原文须补读。',
             dict(cursor=dict(type='integer', minimum=0), page_size=dict(type='integer', minimum=1, maximum=200)), [], self.objects),
            ('read_record_reference', '按本次已枚举药品的精确产品身份读取说明书的指定章节：先本院已确认说明书，没有时查说明书数据包（match_level 说明产品对上的程度）。本院排除页影响的章节只用同批准文号的数据包补充，答复时保留排除页提示并标明补充文字来自说明书数据包。',
             dict(entry_id=dict(type='string'), sections=dict(type='array', minItems=1, maxItems=30, items=dict(type='string', minLength=1, maxLength=100))),
             ['entry_id', 'sections'], self.reference),
            ('calculate_record_values', '只做显式单位换算/乘除/时刻差/日期差；每个输入必须含已交付原文范围、字面值和单位。'
             'hours_between 要求原文写有时刻，输出单位 h；days_between 计算日期差（不含首日），输出单位 天，原文只有日期时用它。'
             '原文写给药频次（如 bid、q8h、每日两次）时，它表示的每日次数可作输入，单位写 次/日（如 20 mg 乘 2 次/日，输出单位 mg*次/日）。'
             '返回公式、来源或缺口，不判断合理性。引用计算结果只需写 fact_id，来源由宿主绑定。',
             dict(operation=dict(type='string', enum=['convert_mass', 'multiply', 'divide', 'hours_between', 'days_between']),
                  inputs=dict(type='array', minItems=1, maxItems=2, items=dict(type='object', additionalProperties=False,
                      properties=dict(source_ref=dict(type='string'), subrange=dict(type='object', additionalProperties=False,
                          properties=dict(start=dict(type='integer'), end=dict(type='integer')), required=['start','end']),
                          value=dict(type=['string','number'], description='照原文字面写，不补年份、不补时刻、不改写格式。'),
                          unit=dict(type='string', description='数值写原文单位；原文给药频次表示的每日次数写 次/日；hours_between/days_between 的日期或时刻固定写 datetime。')),
                      required=['source_ref','subrange','value','unit'])),
                  output_unit=dict(type='string')), ['operation','inputs','output_unit'], self.calculate),
        ]
        if self.supplement_files:
            tools.append((supplements.READ_TOOL,
                '读取本次附件的原文。用首包中的附件句柄。cursor=0 从头读或筛选；续读保持同一附件及关键词，使用 next_cursor。'
                '关键词命中任意一个即返回该行或块。只有实际收到的原文范围可以引用。',
                dict(attachment=dict(type='string', minLength=1, maxLength=80),
                     cursor=dict(oneOf=[dict(type='integer', const=0), dict(type='string', maxLength=100)]),
                     keywords=dict(type='array', maxItems=20, items=dict(type='string', minLength=1, maxLength=100))),
                ['attachment', 'cursor'], self.read_supplement))
        # BoundDocumentInput inherits this installer but has its own runtime and
        # delivery contract; it must not acquire this record-loop tool.
        if self.findings_enabled:
            tools.append(('record_finding', '记录已核实的条件或线索；多条发现请用findings数组一次记录（最多20条，逐条返回结果）；同一label覆盖。supported/contradicted必须提供已交付来源及逐字quote。'
                '它是工作记录，不替代报告和报告引用核对。',
                dict(label=dict(type='string', minLength=1, maxLength=60, description='要核对的条件或线索'),
                     status=dict(type='string', enum=['supported','contradicted','not_found','out_of_record'],
                         description='supported有原文支持；contradicted原文明确相反；not_found已查未见；out_of_record病历外不核'),
                     source_ref=dict(type='string', minLength=1),
                     quote=dict(type='string', minLength=1, maxLength=120, description='该source_ref已交付原文中的逐字片段'),
                     note=dict(type='string', maxLength=120)), ['label','status'], self.record_finding))
            # An explicit exit: the host closes tools and asks for the report.
            tools.append(('finish_findings', '所有需要核对的条件或线索都已用record_finding记录后调用，结束核查；'
                '工具随即关闭，接着按报告格式提交最终报告。', {}, [], self.finish_findings))
        for name, description, properties, required, execute in tools:
            schema = dict(type='object', properties=properties, required=required, additionalProperties=False)
            finding_schema = schema
            if name == 'record_finding':
                schema = dict(type='object', oneOf=[schema, dict(type='object', additionalProperties=False,
                    properties=dict(findings=dict(type='array', minItems=1, maxItems=20, items=finding_schema)),
                    required=['findings'])])
            def dispatch(args, execute=execute, schema=schema, tool_name=name):
                if tool_name == 'record_finding':
                    result = self.record_findings(args, schema['oneOf'][0])
                else:
                    Draft202012Validator(schema).validate(args)
                    result = execute(args)
                return ToolDispatchResult(result)
            self.tool_set.schemas.append(dict(type='function', function=dict(name=name, description=description, parameters=schema)))
            self.tool_set.executors[name] = dispatch
            self.tool_set.spec_table[name] = ToolSpec(name, Realm.HOST_CONTEXT, 'read', False, False, required_context=('encounter_context',))
            self.tool_set.budget_class_table[name] = BudgetClass.WORK
            self.tool_set.redact_args_table[name] = lambda args: dict(parameter_names=sorted(args))
            # Reason codes and operation shape only; literal values stay out of the trace.
            self.tool_set.redact_result_table[name] = lambda result: {k:result[k] for k in ('ok','reason_codes','status','missing') if k in result}
        from app.services.material_blocks.compute import time_value_format
        self.tool_set.redact_args_table['calculate_record_values'] = lambda args: dict(parameter_names=sorted(args),
            operation=args.get('operation'), output_unit=args.get('output_unit'),
            input_units=[i.get('unit') for i in args.get('inputs') or [] if isinstance(i, dict)],
            input_formats=[dict(source_ref=i.get('source_ref'),
                subrange={k:v for k,v in (i.get('subrange') or {}).items()
                          if k in ('start', 'end') and type(v) is int}
                    if isinstance(i.get('subrange'), dict) else None,
                value_format=time_value_format(i.get('value')))
                for i in args.get('inputs') or [] if isinstance(i, dict)])
        if self.findings_enabled:
            self.tool_set.redact_args_table['record_finding'] = lambda args: dict(parameter_names=sorted(args))
            self.tool_set.redact_result_table['record_finding'] = lambda result: {
                **{k:result[k] for k in ('ok','error_code','source_error_code','error_fields','repeated_rejection') if k in result},
                **({'results':[{k:r[k] for k in ('ok','error_code','source_error_code','error_fields') if k in r}
                    for r in result['results']]} if 'results' in result else {})}

    def read_supplement(self, args):
        from app.services.material_blocks.supplements import read_attachment
        return read_attachment(self.conn, self.run_id, self.supplement_files, self.delivery.supplements,
                               self.loop_budget, args)

    def record_findings(self, args, schema):
        def invalid(errors):
            fields, descriptions = [], []
            for error in errors:
                path = '.'.join(str(p) for p in error.absolute_path)
                field = path or ('/'.join(k for k in error.validator_value if k not in error.instance)
                    if error.validator == 'required' else 'arguments')
                fields.append(dict(field=field, code=error.validator))
                if error.validator in ('maxLength', 'minLength', 'maxItems', 'minItems'):
                    detail = f'实际长度 {len(error.instance)}，{ "上限" if error.validator.startswith("max") else "下限" } {error.validator_value}'
                elif error.validator == 'enum':
                    detail = f'实际取值 {encoded(error.instance)}，允许值 {encoded(error.validator_value)}'
                elif error.validator == 'type':
                    detail = f'实际类型 {type(error.instance).__name__}，要求 {error.validator_value}'
                else:
                    detail = '必填字段缺失' if error.validator == 'required' else '参数结构不符合要求'
                descriptions.append(f'{field}: {detail}')
            return dict(ok=False, tool='record_finding', error_code='finding_arguments_invalid',
                error_fields=fields, error='；'.join(descriptions) + '。请修正后重试。')
        def one(value):
            if isinstance(value, dict) and value.get('status') in ('not_found', 'out_of_record'):
                value = {k:v for k,v in value.items() if not (
                    k in ('quote', 'source_ref') and isinstance(v, str) and not v.strip())}
            errors = list(Draft202012Validator(schema).iter_errors(value))
            result = self._finding_rejected(value, invalid(errors)) if errors else self.record_finding(value)
            self.steps.append(dict(step='record_finding', **{k:result[k] for k in
                ('ok','error_code','source_error_code','error_fields') if k in result}))
            return result
        if not isinstance(args, dict) or 'findings' not in args:
            return one(args)
        if isinstance(args['findings'], str):
            # Models sometimes send the array JSON-encoded; decode it, never guess.
            try:
                args = {**args, 'findings': json.loads(args['findings'])}
            except ValueError:
                pass
        # Validate the container separately so one bad row never rejects its peers.
        container = dict(type='object', additionalProperties=False, required=['findings'],
            properties=dict(findings=dict(type='array', minItems=1, maxItems=20)))
        errors = list(Draft202012Validator(container).iter_errors(args))
        if errors:
            result = self._finding_rejected(args, invalid(errors))
            self.steps.append(dict(step='record_finding', ok=False, error_code=result['error_code'], error_fields=result['error_fields']))
            return result
        results = [{**{k:v for k,v in one(value).items() if k != 'findings'}, 'index':i}
            for i,value in enumerate(args['findings'])]
        saved = [r for r in results if r['ok']]
        return dict(ok=bool(saved), tool='record_finding', results=results, recorded_count=len(saved),
            findings=[{k:v for k,v in f.items() if k != 'note'} for f in self.findings.values()],
            unchanged=bool(saved) and all(r.get('unchanged') for r in saved),
            notice=f'本次记录成功{len(saved)}条，失败{len(results)-len(saved)}条；按index处理失败条目，重复被拒的条目按提示转写报告notes。')

    def _finding_rejected(self, args, result):
        # Run-local only, including schema errors and failed rows in mixed batches.
        key = hashlib.sha256(encoded(args).encode()).hexdigest()
        failures = getattr(self, '_finding_rejections', {})
        failures[key] = failures.get(key, 0) + 1
        self._finding_rejections = failures
        repeated = failures[key] > 1
        result['repeated_rejection'] = repeated
        if repeated:
            result['error'] = ((result.get('diagnostic') or result['error'].removesuffix('。请修正后重试。')) +
                '。同一参数已再次被拒绝，请将该条转写到最终报告 notes 并明确标为需人工；'
                '不要反复提交或改写原文。继续核查其他项，或按原格式提交报告。')
        return result

    def _finding_source(self, ref, *, closing=False):
        from app.services.patient_record_result_contract import _record_ref
        from app.services.material_blocks.supplements import resolve_ref
        claim = dict(source_ref=ref)
        if ref.startswith('sup_'):
            return resolve_ref(self.conn, self.run_id, claim, 'patient_data', self.delivery)
        if closing:
            return _record_ref(self.conn, self.run_id, claim, model_delivery=self.delivery)
        return _record_ref(self.conn, self.run_id, claim)

    def record_finding(self, args):
        def rejected(code, diagnostic, hint):
            return self._finding_rejected(args, dict(ok=False, tool='record_finding', error_code=code,
                diagnostic=diagnostic, error=diagnostic + '；' + hint + '。请修正后重试。'))
        label, status = args['label'].strip(), args['status']
        ref, quote = args.get('source_ref'), args.get('quote')
        if not label:
            return rejected('finding_label_empty', '检查项名称不能为空白', '请填写要核对的条件名称')
        if status in ('supported','contradicted') and (not ref or not quote):
            return rejected('finding_source_quote_required', 'supported/contradicted必须同时提供source_ref和quote', '请先读取原页，再引用连续短片段')
        if quote and not ref:
            return rejected('finding_source_required', 'quote必须同时提供source_ref', '请使用读取回执中的source_ref')
        if status == 'not_found' and not looked_for(label, self.searched):
            hint = '”“'.join(label_terms(label)[:3]) or label
            return rejected('finding_not_searched', 'not_found未完成相关关键词查找',
                f'请先用patient_record_search按“{hint}”等关键词查找，再记not_found')
        page_no, subrange = None, None
        if ref:
            if not self.delivery.ranges.get(ref):
                return rejected('finding_source_not_delivered', 'source_ref未在本次运行实际交付',
                    '请重新读取该页，使用实际读取回执中的source_ref及原文')
            # Resolve the server-registered original, never the message history
            # or the model's note. Check the quote's exact absolute interval.
            source, source_error = self._finding_source(ref)
            if source is None:
                reasons = dict(ref_not_delivered='没有本次读取回执', locator_or_quality_missing='来源定位或识别质量信息缺失',
                    candidate_not_citable='该来源不符合可引用条件', frozen_identity_mismatch='来源与冻结病历版本不符',
                    frozen_document_mismatch='来源与冻结文档不符', snapshot_locator_changed='来源定位已变化',
                    receipt_shape_invalid='读取回执格式不完整', PATIENT_RECORD_SOURCE_INVALID='来源不属于本次可读病历',
                    supplement_receipt_invalid='补充资料读取回执格式不完整',
                    supplement_role_mismatch='参考附件不能登记为患者资料发现')
                kind = '本次补充患者资料原文' if ref.startswith('sup_') else '本次病历原文'
                result = rejected('finding_source_unverifiable', f'source_ref无法核验为{kind}：' + reasons.get(source_error, '来源或权限校验未通过'),
                    '请重新读取该页，使用本次读取回执的source_ref；仍被拒绝时在报告附注中记为需人工')
                result['source_error_code'] = source_error if source_error in reasons else 'source_validation_failed'
                return result
            page_no = source.get('page_no')
            if quote:
                text, offset = source['excerpt'], source['start']
                matched = literal_quote_range(text, quote, offset,
                    lambda a,b: self.delivery.allows(ref, a, b))
                if matched is None:
                    intervals = self.delivery.ranges.get(ref) or []
                    ranges = '、'.join(f'[{start},{end})' for start,end in intervals)
                    where = (f'第{page_no}页；' if type(page_no) is int else '') + f'已交付字符区间：{ranges}'
                    literal = literal_quote_range(text, quote, offset, lambda a,b: True) is not None
                    nearest = None if literal else nearest_delivered_quote(text, offset, intervals, quote)
                    # The snippet goes to the model only; diagnostics and the trace keep the code.
                    suggestion = (f'。原文中最接近的逐字片段是“{nearest}”；它支持你的判断时原样复制作为quote，不支持时重新读取该页' if nearest else '')
                    return rejected('finding_quote_not_delivered' if literal else 'finding_quote_not_literal',
                        'quote逐字片段在原文中存在但跨出已交付区间' if literal else 'quote不是该source_ref原文中的逐字片段',
                        where + suggestion + '。请缩短为已交付区间内连续的一小段；保留原文空白与标点，不拼接跨段或不同source_ref的文字；同页续读也可能返回新的source_ref，请使用对应回执；或重新读取该页/续读未交付部分')
                start, end = matched
                quote = text[start:end]
                subrange = dict(start=offset + start, end=offset + end)
                args = {**args, 'quote':quote}
        previous = self.findings.get(label)
        unchanged = previous is not None and all(previous.get(key) == args.get(key)
            for key in ('status', 'source_ref', 'quote', 'note'))
        if not unchanged:
            self.findings[label] = dict(label=label, status=status, source_ref=ref,
                page_no=page_no, quote=quote, **({'subrange':subrange} if subrange else {}),
                **({'note':args['note']} if 'note' in args else {}))
        return dict(ok=True, tool='record_finding', findings=[
            {k:v for k,v in finding.items() if k != 'note'} for finding in self.findings.values()],
            **({'unchanged': True} if unchanged else {}),
            notice=('该条已记录且内容未变；所有条件或线索都已记录后请调用 finish_findings 结束核查。' if unchanged else
                f'已记录{len(self.findings)}条。所有需要核对的条件或线索都有记录后，不要再找额外佐证，调用 finish_findings 结束核查；报告中的病历引用可直接使用这些 source_ref。'))

    def finish_findings(self, args):
        if not self.findings:
            return dict(ok=False, tool='finish_findings', error='尚未记录任何发现，请先用record_finding记录已核实的条件或线索（含not_found）。')
        return dict(ok=True, tool='finish_findings', finding_count=len(self.findings),
            notice='核查已结束，工具即将关闭，请按报告格式提交最终报告。')

    def objects(self, args):
        from app.services.material_blocks.record_index import catalogue, INDEX_PAGE_SIZE
        return dict(ok=True, **catalogue(self.index_snapshot,
            cursor=args.get('cursor', 0), page_size=args.get('page_size', INDEX_PAGE_SIZE),
            page_args=getattr(self, 'page_args', False)))

    def index_objects(self):
        return [o for o in self.preparation.enumerated_objects.values()
                if o['block_id'] != 'record.original_pages'] + list(self.preparation.navigation_pages.values())

    def reference(self, args):
        row = self.delivery.expected.get(args['entry_id'])
        if row is None:
            raise HTTPException(404, 'PATIENT_RECORD_OBJECT_NOT_FROZEN')
        if self.conn is None or self.registry is None:
            return dict(ok=True, results=[], reason_codes=['label_reader_unavailable'])
        from app.services.material_blocks.label_sections import LabelReader
        with material_connection_scope(self.conn, self.cancelled):
            result = LabelReader(self.conn, self.run_id, self.context['user_id'], self.registry,
                checkpoint=lambda: self.loop_budget.admit(self.loop_budget.payload([], [], {})))(row, sections=args['sections'])
        if any(reason in ('label_access_denied', 'label_source_changed') for reason in result['reason_codes']):
            raise HTTPException(409, 'PATIENT_RECORD_REFERENCE_SCOPE_CHANGED')
        from app.services.label_library import section_aliases
        from app.services.material_blocks.label_catalog import product_input
        from app.services.tool_runtime.reference_data_tools import label_fallback
        product = product_input(row)
        result.update(label_fallback(result, dict(name=row.get('name') or product['generic_name'],
            route=product['route'], specification=product['specifications'],
            approval_number=product['approval_number']), args['sections'], self.registry))
        missing = {s for s in args['sections'] if not any(
            r['section_name'] in section_aliases(s) for r in result['results'])}
        result['reason_codes'] = list(dict.fromkeys([*result['reason_codes'],
            *('label_section_missing:' + s for s in sorted(missing))]))
        return dict(ok=True, entry_id=args['entry_id'], **result)

    def calculate(self, args):
        from app.services.patient_record_result_contract import _record_ref, _literal_field
        refs, gaps = [], []
        for value in args['inputs']:
            ref, reason = _record_ref(self.conn, self.run_id, {k:value[k] for k in ('source_ref','subrange')})
            if not ref or not self.delivery.allows(value['source_ref'], **value['subrange']):
                gaps.append(reason or 'input_not_delivered'); continue
            raw, unit, text = str(value['value']), value['unit'], ref['excerpt']
            if unit == 'datetime':
                from app.services.material_blocks.compute import datetime_written_in
                present = datetime_written_in(raw, text)
            else:
                present = _literal_field(raw, text) and (not unit or _literal_field(unit, text))
            if unit and unit != 'datetime':
                present |= _literal_field(raw + unit, text) or _literal_field(raw + ' ' + unit, text)
            if unit == DAILY_COUNT_UNIT and not present:
                try:
                    present = Decimal(raw) in written_doses_per_day(text)
                except (InvalidOperation, TypeError):
                    pass
            if not present:
                gaps.append('input_value_or_unit_not_in_original'); continue
            refs.append(ref)
        result = dict(ok=True, algorithm_version='record_arithmetic/v1', operation=args['operation'],
            inputs=deepcopy(args['inputs']), record_refs=refs, unit=args['output_unit'], missing=gaps)
        def missing_result(missing):
            instructions = {
                'input_not_delivered': '输入所指原文尚未实际交付，请先读取对应原文，再使用已交付的范围计算。',
                'input_value_or_unit_not_in_original': '输入数值或单位未在所指原文范围内出现，请核对原文并修正数值、单位或范围；不得猜测补值。',
                'unit_mismatch': '输入单位、输出单位或输入数量不符合本运算要求，请按工具声明核对并修正；不能换算时改用其它依据。',
                'date_precision_requires_days': '原文只有日期没有时刻，无法按小时计算，请改用 days_between（输出单位 天）计算日期差，不要补成零点时刻。',
                '起止一个有年份一个没有，需人工核对': '起止一个有年份一个没有，需人工核对；不得从别处借年份或删除原文年份。',
                '原文无年份，可能跨年，需人工核对年份': '原文无年份，可能跨年，需人工核对年份；不得猜测补年份。',
                '原文无年份，区间跨 2 月底，需人工核对年份': '原文无年份，区间跨 2 月底，需人工核对年份；不得假定是否闰年。',
                'input_count': '本运算需要两个输入，请从已交付原文补齐第二个输入；原文没有时无法计算。',
                'non_finite': '计算结果不是有限数值，请核对输入数值及数量级，无法获得有效数值时停止本项计算。',
            }
            return dict(result, status='missing', missing=missing, instruction=' '.join(dict.fromkeys(
                instructions.get(code, '输入来源、数值或日期格式无法核对，请读取并核对原文后修正输入。')
                for code in missing)) + ' 缺口无法补齐时把该项标为需人工后继续，不要重复同一调用。')
        if gaps:
            return missing_result(gaps)
        try:
            values = [v['value'] for v in args['inputs']]
            units = [v['unit'] for v in args['inputs']]
            op, unit = args['operation'], args['output_unit']
            if op == 'convert_mass':
                from app.services.material_blocks.compute import MASS_TO_MG
                if len(values) != 1 or units[0] not in MASS_TO_MG or unit not in MASS_TO_MG: raise ValueError('unit_mismatch')
                number = float(values[0]) * MASS_TO_MG[units[0]] / MASS_TO_MG[unit]
                formula = f'{values[0]} {units[0]} * {MASS_TO_MG[units[0]]} / {MASS_TO_MG[unit]}'
            elif op in ('hours_between', 'days_between'):
                hours = op == 'hours_between'
                if len(values) != 2 or unit != ('h' if hours else '天') or any(u != 'datetime' for u in units):
                    raise ValueError('unit_mismatch')
                from app.services.material_blocks.compute import time_difference
                difference = time_difference(str(values[0]), str(values[1]), allow_negative=True)
                if hours and difference['granularity'] != 'datetime': raise ValueError('date_precision_requires_days')
                # A calendar date difference, never a dosing-day count.
                number, formula = ((difference['value'], difference['formula']) if hours else
                                   (difference['crossed_date_days'], f'{values[1]} - {values[0]}（日期差，不含首日）'))
            else:
                if len(values) != 2: raise ValueError('input_count')
                wanted = '*'.join(units) if op == 'multiply' else '/'.join(units)
                if unit != wanted: raise ValueError('unit_mismatch')
                number = float(values[0]) * float(values[1]) if op == 'multiply' else float(values[0]) / float(values[1])
                formula = f'{values[0]} {"*" if op == "multiply" else "/"} {values[1]}'
            if not math.isfinite(number): raise ValueError('non_finite')
            from app.services.material_blocks.compute import calculation_display
            display = calculation_display(number, unit, crossed_date_days=(
                difference['crossed_date_days'] if op == 'hours_between' else None))
            text = f'{formula} = {display}'
            identity = hashlib.sha256(encoded([args, refs, formula, number]).encode()).hexdigest()[:24]
            return dict(result, status='computed', fact_id='calc_' + identity,
                        formula=formula, result=number, text=text, display=display)
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            return missing_result([str(exc)])

    def input_sent(self, messages):
        # Parse exactly the request, including the finalizer's reduced results.
        # No activation from dispatch, retrieval or the trace preview.
        from app.services.material_blocks.supplements import READ_TOOL
        for message in messages:
            if self.findings_enabled and message.get('role') == 'tool':
                self.sent_tool_hashes.add(hashlib.sha256(encoded(message).encode()).hexdigest())
            if message.get('role') not in ('user', 'tool'): continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            if digest in self.sent_hashes: continue
            if isinstance(payload, dict) and 'prepared_materials' in payload:
                packets = payload['prepared_materials']
                if packets != self.materials:
                    ranges = [r for packet in packets if packet.get('attachment')
                              for r in self.delivery.supplements.sent(packet)]
                    if ranges:
                        self.steps.append(dict(step='material_supplement_delivery', payload_hash=digest,
                            supplement_ranges=ranges))
                        self.sent_hashes.add(digest)
                    continue
                self.delivery.activate(packets)
                if getattr(self, 'compact_view', None) is not None and getattr(self, 'first_full_pages', 0) is None:
                    self.first_full_pages, self.first_partial_pages = self._first_full_pages()
                refs = [o['source'] for m in packets for o in m.get('originals', [])]
                # A declared record.original_pages carries its originals in items.
                refs.extend(i['source'] for m in packets if self._declared(m)
                            for i in m.get('items', []) if isinstance(i.get('source'), dict))
                self.steps.append(dict(step='material_model_delivery', payload_hash=digest,
                    input_tokens_estimated=self.loop_budget.estimate_tokens(self.loop_budget.payload(messages, self.tool_set.schemas, self.llm_kwargs)),
                    blocks=[dict(block_id=m['block_id'], coverage=m['coverage']) for m in packets],
                    record_ranges=[{k:r[k] for k in ('source_ref','start','end')} for r in refs],
                    supplement_ranges=[dict(source_ref=ref, start=a, end=b)
                        for ref in self.delivery.supplement_receipts for a, b in self.delivery.ranges[ref]],
                    fact_ids=sorted(self.delivery.facts), basis_refs=list(self.delivery.kb_content)))
            elif message.get('role') == 'tool' and isinstance(payload, dict) and payload.get('tool') == READ_TOOL:
                ranges = self.delivery.supplements.sent(payload) if payload.get('ok') is True else []
                if ranges:
                    self.steps.append(dict(step='material_supplement_delivery', tool=READ_TOOL,
                        payload_hash=digest, supplement_ranges=ranges))
            elif (message.get('role') == 'tool' and digest in self.pending and isinstance(payload, dict)
                    and 'reread_suppressed' in payload):
                pass  # A notice is not an original delivery: nothing to register.
            elif message.get('role') == 'tool' and digest in self.pending:
                name = self.pending[digest]
                search_receipt = self.delivery.search_mentions.sent(payload)
                if search_receipt:
                    self.steps.append(dict(step='search_mention_delivery', **search_receipt))
                # Step 1 keeps the old actual-send observer. Object text must
                # never enter its reference-content registry via generic names.
                record_payload = payload.get('source_kind') == 'record'
                delivered = {k:v for k,v in payload.items() if k != 'results'} if record_payload else payload
                self.delivery.receive('patient_record_read_original' if record_payload else
                    'search_skill_kb' if name in ('read_record_reference', 'read_skill_kb_section') else name, delivered)
                if name == 'patient_record_read_original' or (record_payload and payload.get('results')):
                    from app.services.patient_record_slim_tools import full_source
                    sources = [deepcopy(full_source(payload, i['source']))
                               for i in payload.get('items', []) if i.get('source')]
                    self._supplement_sources.extend(sources)
                    if (self.findings_enabled and name == 'patient_record_read_original'
                            and payload.get('ok') is True and sources):
                        tail = sources[-1]
                        token = payload.get('continuation')
                        self.latest_original_tail = (tail if payload.get('has_more') and token
                            and tail.get('source_ref') == token else None)
                if payload.get('status') == 'computed':
                    self.delivery.computed_texts = [*self.delivery.computed_texts, payload['text']]
                    if name == 'calculate_record_values' and payload.get('fact_id'):
                        refs = [dict(source_ref=r['source_ref'], subrange=dict(start=r['start'], end=r['end']))
                                for r in payload['record_refs']]
                        if refs and all(self.delivery.allows(r['source_ref'], **r['subrange']) for r in refs):
                            fid = payload['fact_id']
                            self.delivery.computations[fid] = deepcopy(payload)
                            self.delivery.facts[fid] = dict(fact_id=fid, dimension='other', record_refs=refs)
                self.steps.append(dict(step='material_supplement_delivery', tool=name, payload_hash=digest,
                    record_ranges=[dict(source_ref=ref,start=a,end=b) for ref,ranges in self.delivery.ranges.items() for a,b in set(ranges)],
                    basis_refs=list(self.delivery.kb_content)))
            else:
                continue
            self.sent_hashes.add(digest)

    def _observe_object_catalogue(self, name, payload, args=None):
        """Catalogue facts shared by both input adapters, independent of delivery/budget policy."""
        frozen_objects = []
        if name in ('patient_record_list_records', 'patient_record_medication_list'):
            from app.services.material_blocks.assembly import CATEGORY, MED_FIELDS, object_location
            kind = 'medications' if name == 'patient_record_medication_list' else next(
                (k for k,v in CATEGORY.items() if v == (args or {}).get('category', payload.get('category'))), None)
            if kind:
                known_objects = {(o['block_id'], o['object_id'])
                    for o in self.preparation.enumerated_objects.values()}
                block = 'record.' + kind
                if (args or {}).get('detail') is True:
                    self.preparation.enumeration_complete.setdefault(block, False)
                for row in payload.get('items', []):
                    key = row.get('entry_id') if kind == 'medications' else row.get('fact_id')
                    if not key: continue  # Pagination fragments are not whole objects.
                    identity = 'm_' + key if kind == 'medications' else kind + '_' + re.sub(r'[^\w-]', '-', key)
                    obj = dict(
                        block_id=block, object_id=identity, entry_id=row.get('entry_id'), record_refs=[],
                        name=str((row.get('fields') or row).get('name') or ''),
                        date=str((row.get('fields') or row).get('date') or ''),
                        locations=[object_location(s) for s in row.get('sources', [])])
                    if (args or {}).get('detail') is True:
                        self.requested_object_ids.add((block, identity))
                    if (block, identity) not in known_objects:
                        self.preparation.enumerated_objects[(block, identity)] = obj
                        frozen_objects.append(deepcopy(obj))
                        known_objects.add((block, identity))
                    if (kind == 'medications' and self.plan['ledger_mode'] == 'medication_entries'
                            and row.get('classification') == 'drug' and row.get('source_role') in ('order','discharge_medication')):
                        self.delivery.expected.setdefault(key, {k:row.get(k) for k in MED_FIELDS})
                # Only a contiguous unfiltered enumeration from cursor zero can
                # close the catalogue. A search/late page cannot prove coverage.
                available = (payload.get('ok') is True and isinstance(payload.get('items'), list)
                    and 'has_more' in payload and (bool(payload['items']) or
                        payload.get('status') in ('complete','partial')) and payload.get('status') not in
                    ('unavailable','classification_unavailable','not_ready'))
                if available and not (args or {}).get('query'):
                    pages = self.enumeration_pages.setdefault(block, {})
                    pages[(args or {}).get('cursor', 0)] = payload.get('next_cursor') if payload.get('has_more') else None
                    cursor, seen = 0, set()
                    while cursor in pages and cursor not in seen:
                        seen.add(cursor)
                        cursor = pages[cursor]
                        if cursor is None:
                            self.preparation.enumeration_complete[block] = True
                            if kind == 'medications': self.delivery.expected_complete = True
                            break
        if frozen_objects:
            self.steps.append(dict(step='material_object_snapshot',
                resource_snapshot={k:self.context[k] for k in ('encounter_id','version_id','parse_run_id')},
                objects=frozen_objects))

    def returned(self, name, payload, args=None):
        if name == 'patient_record_read_original' and self.latest_original_tail and (
                (args or {}).get('continuation') == self.latest_original_tail.get('source_ref')):
            self.latest_original_tail = None
        self.delivery.search_mentions.returned(name, payload, args)
        self.pending[hashlib.sha256(encoded(payload).encode()).hexdigest()] = name
        self._observe_object_catalogue(name, payload, args)
        from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES, safe_record_args
        record_tool = name in PATIENT_RECORD_TOOL_NAMES
        observed_args = (safe_record_args(args or {}, tool_name=name) if record_tool else
            dict(parameter_names=sorted(args or {})) if name == 'record_finding' else
            {k:v for k,v in (args or {}).items() if k in ('page_no','unit_id','record_document_id','start_unit_id','end_unit_id','source_ref','continuation','cursor','page_size','entry_id','sections','operation')})
        self.steps.append(dict(step='material_tool_return', tool=name,
            payload_hash=hashlib.sha256(encoded(payload).encode()).hexdigest(),
            args=observed_args,
            **(dict(logical_result_count=sum(i.get('kind') not in ('json_fragment','metadata_fragment')
                    for i in payload.get('items', [])) + len({i['item_index'] for i in payload.get('items', [])
                        if i.get('kind') == 'json_fragment'}), serialized_chars=len(encoded(payload)),
                    search_scope=deepcopy(payload.get('search_scope')))
                if name == 'patient_record_search' else {}),
            has_more=bool(payload.get('has_more')), continuation=None if record_tool else payload.get('continuation'),
            **(dict(model_visible_count=len(payload.get('results', [])),
                delivered_basis=[dict(source_ref=h.get('source_ref'),
                    content_chars=len(str(h.get('content') or '')), truncated=bool(h.get('truncated')))
                    for h in payload.get('results', [])])
                if name in ('search_skill_kb', 'read_record_reference', 'read_skill_kb_section') else {})))

    def _object_delivered(self, obj, delivery=None):
        """`delivery` defaults to the actual model-visible set; a probe set is
        used only to name what the first packet would leave unread."""
        allows = (self.delivery if delivery is None else delivery).allows
        refs = obj.get('record_refs') or []
        if refs and all(allows(r['source_ref'], **r['subrange']) for r in refs): return True
        # Objects omitted before linking still have frozen source coordinates.
        for loc in self._delivery_locations(obj):
            if not self._location_delivered(loc, delivery): return False
        return bool(obj.get('locations'))

    def _delivery_locations(self, obj):
        locations = obj.get('locations', [])
        # All physical ranges are required for a declared original fragment.
        if self.DELIVERY_LOCATIONS is not None and obj.get('block_id') != 'record.original_pages':
            return locations[:self.DELIVERY_LOCATIONS]
        return locations

    def _material_declarations(self):
        # Use the frozen declaration. The default plan is navigation.
        return (config(self.version).get('material_plan') or {}).get('blocks', [])

    def findings_closeout_pending(self):
        """Return known pending and readable counts, plus one live read locator."""
        declared = {item['block'] for item in self._material_declarations()}
        if not (declared or self.requested_object_ids):
            return 0, 0, None
        documents = {d['document_id'] for d in (self.context.get('directory') or {}).get('items', [])
                     if d.get('unit_ids')}
        pending = readable = 0
        locator = continuation = None
        tail = self.latest_original_tail
        for key, obj in self.preparation.enumerated_objects.items():
            if (obj['block_id'] not in declared and key not in self.requested_object_ids
                    or self._object_delivered(obj)):
                continue
            pending += 1
            missing = [loc for loc in self._delivery_locations(obj)
                       if self._location_readable(loc) and (not loc.get('record_document_id')
                           or loc['record_document_id'] in documents) and not self._location_delivered(loc)]
            if not missing:
                continue
            readable += 1
            if locator is None:
                first = missing[0]
                keys = ('record_document_id',) if first.get('record_document_id') else ('page_no', 'unit_id')
                locator = {k: first[k] for k in keys if first.get(k) is not None}
            if tail and continuation is None:
                # Recommend a cursor only when its same-unit suffix can fill
                # a missing range. A partial read elsewhere is just navigation.
                for loc in missing:
                    if (not loc.get('record_document_id') and loc.get('unit_id') == tail.get('unit_id')
                            and all(loc.get(k) in (None, tail.get(k))
                            for k in ('page_no', 'version_id', 'parse_run_id', 'locator'))
                            and type(tail.get('end')) is int and type(tail.get('unit_length')) is int):
                        start = max(tail['end'], loc.get('start') or 0)
                        end = min(tail['unit_length'], loc.get('end') or tail['unit_length'])
                        if start < end and not self._location_delivered(dict(loc, start=start, end=end)):
                            continuation = dict(continuation=tail['source_ref'])
                            break
        return pending, readable, continuation or locator

    @staticmethod
    def _location_readable(loc):
        return bool(loc.get('record_document_id')) or (bool(loc.get('unit_id')) and
            (type(loc.get('page_no')) is int or loc.get('locator',{}).get('kind') == 'snapshot_detail'
             or loc.get('source_kind') == 'mda_medcase'))

    def _location_delivered(self, loc, delivery=None):
        if not self._location_readable(loc):
            return False
        if loc.get('record_document_id'):
            # A document is covered only when every authoritative unit is
            # delivered in full, including units deferred by max_packages.
            doc = next((d for d in self.context['directory']['items']
                        if d['document_id'] == loc['record_document_id']), None)
            if not doc or not doc.get('unit_ids'): return False
            return all(self._location_delivered(dict(unit_id=uid,
                version_id=self.context['version_id'], parse_run_id=self.context['parse_run_id'],
                source_kind='mda_medcase'), delivery) for uid in doc['unit_ids'])
        delivered = self.delivered_sources() if delivery is None else [s for payload in self._coordinates(delivery) for s in payload]
        physical = []
        for source in delivered:
            if not source.get('physical_spans'):
                physical.append(source)
                continue
            # Delivery windows use fragment offsets; coverage still names the
            # stored units. Only the actually sent intersection covers a line.
            for span in source['physical_spans']:
                start, end = max(source['start'], span['chunk_start']), min(source['end'], span['chunk_end'])
                if start < end:
                    physical.append({**source, 'unit_id':span['unit_id'],
                        'start':span['start']+start-span['chunk_start'],
                        'end':span['start']+end-span['chunk_start']})
        # A compact snapshot source has no locator: its unit_id already names
        # the detail segment within this version/parse, so that match suffices.
        sources = [s for s in physical if all(s.get(k) == loc.get(k)
            for k in ('page_no','unit_id','version_id','parse_run_id','locator')
            if loc.get(k) is not None and (k != 'locator' or 'locator' in s))]
        end = loc.get('end') if type(loc.get('end')) is int else max((s.get('unit_length', 0) for s in sources), default=0)
        cursor = loc.get('start') if type(loc.get('start')) is int else 0
        for source in sorted(sources, key=lambda s:s['start']):
            if source['start'] <= cursor < source['end']:
                cursor = source['end']
        return bool(end) and cursor >= end

    def delivered_sources(self):
        return [source for payload in self.source_coordinates for source in payload]

    @property
    def source_coordinates(self):
        return self._coordinates(self.delivery)

    def _coordinates(self, delivery):
        originals = [o for m in self.materials for o in m.get('originals', [])]
        # original_pages carries originals directly in items. Include HIS rows,
        # and declared PDF pages, so navigation and coverage count actual
        # delivery of their prepared ranges.
        originals.extend(i for m in self.materials if m.get('block_id') == 'record.original_pages'
                         for i in m.get('items', []) if i.get('source', {}).get('unit_id')
                         and (i['source'].get('page_no') is None or self._declared(m)))
        return [[o['source'] for o in originals
                 if delivery.allows(o['source']['source_ref'], o['source']['start'], o['source']['end'])],
                getattr(self, '_supplement_sources', [])]

    def _absence_settled(self, material, coverage):
        """The search scope of a field is the block's fully paged projection
        query plus every object it enumerated. Settled only when that query
        finished with a usable, complete projection and each object is delivered."""
        objects = [c for c in coverage if c['block_id'] == material['block_id']]
        return (self.preparation.enumeration_complete.get(material['block_id']) is True
            and bool(objects) and all(c['delivery_status'] == 'delivered' for c in objects)
            and not any(g['code'] == 'projection_partial' for g in material['gaps']))

    def _manual_finding_facts(self):
        """Revalidate saved literal quotes; never promote labels/notes to judgements."""
        facts = []
        labels = {}
        for finding in self.findings.values():
            ref, quote = finding.get('source_ref'), finding.get('quote')
            if not ref or not quote:
                continue
            source, _ = self._finding_source(ref, closing=True)
            if source is None:
                continue
            position = source['excerpt'].find(quote)
            while position >= 0:
                start = source['start'] + position
                if self.delivery.allows(ref, start, start + len(quote)):
                    fact_id = f'saved_finding_{len(facts)+1}'
                    labels[fact_id] = finding['label']
                    facts.append(dict(fact_id=fact_id, dimension='other',
                        record_refs=[dict(source_ref=ref, subrange=dict(start=start, end=start+len(quote)))]))
                    break
                position = source['excerpt'].find(quote, position+1)
        if not facts:
            return []
        draft = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
            facts=facts, issues=[], gaps=[], ledger=[], notes=[])
        safe = validate_report(self.conn, self.run_id, draft, self.registry,
            medication_deliveries=self.delivery.medications, model_delivery=self.delivery)
        if safe['status'] != 'success':
            return []
        return [{**fact, 'review_status':'needs_manual', 'finding_label':labels[fact['fact_id']]}
                for fact in safe['output_object']['facts']
                if fact['record_evidence_status'] == 'verified']

    def _submitted_absence(self, report, coverage):
        """Join one complete final statement to an existing delivered scope."""
        notes = {n['text'] for n in report['summary_notes'] if not n.get('unverified_fact_ids')}
        if not notes:
            return False

        def literal(value):
            return isinstance(value, str) and bool(value.strip()) and not any(c in value for c in '“”\r\n')

        for receipt in self.delivery.search_mentions.receipts:
            if receipt.get('zero_hits') is not True or receipt.get('general_run_id') != self.run_id or any(
                    receipt.get(k) != self.context[k] for k in ('encounter_id', 'version_id', 'parse_run_id')):
                continue
            scope = receipt.get('search_scope') or {}
            types, documents = scope.get('document_types', []), scope.get('record_document_ids', [])
            if (set(scope) - {'kind', 'document_types', 'record_document_ids'}
                    or not isinstance(types, list) or not isinstance(documents, list)
                    or len(types) > 1 or len(documents) > 1 or not all(literal(v) for v in [*types, *documents])):
                continue  # Multiple/ambiguous ranges are outside this narrow association.
            if scope.get('kind') == 'whole_record' and not types and not documents:
                label = '整份病历'
            elif scope.get('kind') == 'documents' and (types or documents):
                label = '且'.join([*(f'文书类型“{v}”' for v in types), *(f'文书“{v}”' for v in documents)])
            else:
                continue
            if any(literal(word) and f'在{label}范围内，未检索到“{word}”的记录。' in notes
                   for word in receipt['keywords']):
                return True

        from app.services.material_blocks.contracts import resolve_params
        from app.services.material_blocks.registry import BLOCKS
        declarations = self._material_declarations()
        for declaration in declarations:
            block_id, params = declaration['block'], declaration.get('params', {})
            names = params.get('names')
            if (not isinstance(names, list) or not names
                    or sum(d['block'] == block_id for d in declarations) != 1):
                continue
            try:
                resolved = resolve_params(params, self.version.get('material_inputs') or {}, {})
            except KeyError:
                continue  # A scope that needs an unavailable material binding is unknown.
            identity = hashlib.sha256(encoded([block_id, resolved]).encode()).hexdigest()[:24]
            materials = [m for m in self.materials if m['block_id'] == block_id
                and m['block_version'] == declaration['version']
                and m['delivery']['material_id'] == identity]
            if len(materials) != 1 or not self._absence_settled(materials[0], coverage):
                continue
            fields = {g.get('field') for g in materials[0]['gaps'] if g['code'] == 'field_not_found'}
            label = BLOCKS[block_id].label
            if any(literal(field) and field in fields
                   and f'在已声明的“{label}”材料范围内，未记载“{field}”。' in notes for field in names):
                return True
        return False

    def finish(self, raw, *, bounded=False, failure_reason=None, stop_reason=None, terminal=False,
               preserve_previous=False):
        raw_text = raw if isinstance(raw, str) else encoded(raw)
        if hashlib.sha256(raw_text.encode()).hexdigest() != self.last_output_hash and not failure_reason:
            self.observe_output(dict(content=raw_text))
        with material_connection_scope(self.conn, self.cancelled):
            checked = validate_report(self.conn, self.run_id, raw, self.registry,
                medication_deliveries=self.delivery.medications, model_delivery=self.delivery)
        failed = checked['status'] != 'success'
        report = checked['output_object']
        # Discard malformed drafts, not evidence errors. An empty safe report
        # makes no patient claim and preserves the actual-delivery coverage below.
        rejections = checked['audit']['rejections']
        malformed = failed and checked['audit'].get('report_exception_type') != 'HTTPException' and bool(rejections) and all(r['path'] == 'report' and
            r['reason'] not in ('encounter_ref_mismatch', 'PATIENT_RECORD_SCOPE_INVALID',
                               'PATIENT_RECORD_RUN_CANCELLED') for r in rejections)
        # Candidate validation is distinct from final safe preservation. A local
        # shape rejection is repairable even when the shared gate saves peers.
        repair_errors = [r for r in rejections if r['reason'] == 'issue_shape_invalid'
                         or malformed and r['path'] == 'report']
        checked['repair_required'] = bool(repair_errors)
        closing_format_errors = {'issue_shape_invalid', 'report_shape_invalid', 'report_arrays_required',
            'duplicate_json_key', 'unclosed_think_block', 'malformed_json_wrapper', 'report_object_required',
            'report_json_truncated', 'report_json_not_unique_or_missing'}
        checked['format_repair_only'] = bool(repair_errors) and all(
            r['reason'] in closing_format_errors for r in rejections)
        terminal = terminal or bounded or bool(failure_reason)
        degraded = malformed and terminal
        # Name why a bounded run stopped, so unfinished items say why they need manual review.
        from app.services.runtime_limits import stop_label
        # A completed check is a normal close, not an interruption to explain.
        stopped = f'（停止原因：{stop_label(stop_reason)}）' if stop_reason and stop_reason != 'findings_complete' else ''
        # A failed closing call produced no draft at all; that is not a format fault.
        manual = ('收尾未形成可用报告' if failure_reason else '报告格式不合格') + '，未完成检查，需人工复核'
        if degraded:
            checked.update(status='success', error=None)
            checked['warnings'].append('patient_record_report_degraded_needs_manual')
            checked['audit']['degraded_to_manual'] = True
            detail = manual + ('（' + stop_label(failure_reason) + '）'
                if failure_reason and failure_reason != stop_reason else '') + stopped
            previous = getattr(self, '_safe_partial_report', {})
            # Only previously accepted content survives a draft that cannot parse.
            # Rejected items were already removed by the unchanged validator.
            for key in ('facts', 'issues', 'summary_notes'):
                report[key] = deepcopy(previous.get(key, []))
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], detail=detail))
            report['report_degradation'] = dict(reason=failure_reason or 'report_format_invalid', detail=detail)
        if stop_reason == 'cancelled':
            # The runtime discarded the late draft before calling this closeout.
            # Retain only content accepted before cancellation was observed.
            previous = getattr(self, '_safe_partial_report', {})
            for key in ('facts', 'issues', 'summary_notes'):
                report[key] = deepcopy(previous.get(key, report[key]))
            checked.update(status='cancelled', error='user_stop')
        if terminal or preserve_previous:
            saved = deepcopy(getattr(self, '_safe_partial_report', {}).get('facts', []))
            with material_connection_scope(self.conn, self.cancelled):
                saved += self._manual_finding_facts() if self.findings_enabled else []
            # A bounded model report may omit previously saved literal facts.
            # Keep them as verified quotes requiring judgement, never issues.
            def evidence_key(fact):
                return (fact.get('finding_label'), fact.get('assertion'), tuple((r.get('source_ref'), r.get('start'),
                    r.get('end'), r.get('excerpt')) for r in fact.get('record_refs', [])))
            existing = {evidence_key(fact) for fact in report['facts']}
            ids = {fact['fact_id'] for fact in report['facts']}
            preserved = 0
            for fact in saved:
                if evidence_key(fact) in existing:
                    continue
                index = len(report['facts']) + 1
                while f'saved_finding_{index}' in ids:
                    index += 1
                fact['fact_id'] = f'saved_finding_{index}'
                ids.add(fact['fact_id'])
                existing.add(evidence_key(fact))
                report['facts'].append(fact)
                preserved += 1
            checked['audit']['preserved_manual_findings'] = preserved
            if preserved:
                if all(fact.get('record_evidence_status') == 'verified' for fact in report['facts']):
                    report['record_evidence_status'] = 'verified'
                checked['audit'].update(facts=deepcopy(report['facts']),
                    record_evidence_status=report['record_evidence_status'])
        report['record_reading_contract'] = config(self.version).get('record_reading_contract', CONTRACT)
        rows = {r['entry_id']:r for r in report['ledger']}
        for key, entry in self.delivery.expected.items():
            row = rows.setdefault(key, dict(entry_id=key, name=entry.get('name') or key,
                source_role=entry.get('source_role'), verdict='not_checked', reason='未完成判断' + stopped))
            objects = [o for o in self.preparation.enumerated_objects.values() if o.get('entry_id') == key]
            if failed or not objects or not any(self._object_delivered(o) for o in objects):
                row.update(verdict='not_checked', reason=(manual + stopped if degraded
                    else '报告未通过依据核验，需人工复核' if failed else '病历原文未交付，需补查'))
                row.pop('dimensions', None)
        report['ledger'] = list(rows.values())
        report['ledger_missing_entries'] = []
        declared_blocks = {b['block'] for b in self.plan['blocks']}
        observed_coverage = [dict(block_id=o['block_id'], object_id=o['object_id'], entry_id=o.get('entry_id'),
            delivery_status='delivered' if self._object_delivered(o) else 'not_delivered',
            check_status=rows.get(o.get('entry_id'), {}).get('verdict', 'not_checked'))
            for o in self.preparation.enumerated_objects.values()]
        # Frozen declarations and explicitly requested detailed objects require
        # delivery. Plain catalogue navigation does not expand the obligation.
        def required(obj):
            return (obj['block_id'] in declared_blocks
                or (obj['block_id'], obj['object_id']) in self.requested_object_ids)
        for obj in observed_coverage:
            obj['required_delivery'] = required(obj)
        coverage = observed_coverage
        required_coverage = [o for o in coverage if o['required_delivery']]
        navigation = [o for o in observed_coverage if not required(o)]
        required_blocks = declared_blocks | {block for block, _ in self.requested_object_ids}
        expected_complete = self.delivery.expected_complete and all(self.preparation.enumeration_complete.values())
        required_expected_complete = self.delivery.expected_complete and all(done for block,done in
            self.preparation.enumeration_complete.items() if block in required_blocks)
        # All protective closeouts are interruptions, never proof of coverage.
        cut_short = bounded or bool(failure_reason) or degraded or terminal and bool(repair_errors)
        # Question-scoped work need not read every prepared object. Its saved
        # findings still cannot prove a full skill checklist: the read-only
        # presentation labels that denominator unknown.
        question = self.plan['ledger_mode'] == 'not_applicable'
        scoped = self.findings_enabled and bool(self.findings)
        # Name each cause, so a display can tell "checked, evidence short" from "not checked".
        causes = dict(interrupted=failed or cut_short,
            degraded_to_manual=checked['audit'].get('degraded_items_to_manual', False),
            material_incomplete=not question and (not required_expected_complete or (
                not scoped and any(c['delivery_status'] != 'delivered' for c in required_coverage))),
            items_not_checked=any(r['verdict'] in ('not_checked', 'partial_checked') for r in rows.values()),
            class_confirmation=any(r['verdict'] == 'class_confirmation_required' for r in rows.values()))
        from app.services.material_blocks.registry import BLOCKS
        # Withheld blocks were prepared but not sent; their gaps still count.
        withheld = getattr(self, 'withheld_materials', [])
        prepared = [*self.materials, *withheld]
        # field_not_found is settled as "not recorded" only when its search
        # scope was fully read and delivered; otherwise it may be a miss.
        settled = {m['block_id'] for m in self.materials if self._absence_settled(m, required_coverage)}
        # A question-scoped run never asked for the default fields; a missing
        # one the question needs is the model's own finding or gap.
        material_gap = any((g['code'] == 'field_not_found' and m['block_id'] not in settled and not scoped)
            or g['code'] in ('projection_partial', 'classification_unavailable', 'basis_retrieval_failed')
            or g['code'].startswith('prefetch_') for m in prepared for g in m['gaps'])
        causes['material_gap'] = not question and material_gap
        for material in self.materials:
            if material['block_id'] not in settled or scoped: continue
            label = getattr(BLOCKS.get(material['block_id']), 'label', None) or material['block_id']
            for field in dict.fromkeys(g.get('field') for g in material['gaps'] if g['code'] == 'field_not_found'):
                report['gaps'].append(dict(code='record_evidence_missing', fact_ids=[],
                    detail=f'病历未记录{field or "所需字段"}（{label}已全部查找并交付，未见该字段），依赖该字段的判断需人工'))
        blocks = []
        supplements_coverage = self.delivery.supplements.coverage(self.run_id, self.supplement_files)
        supplement_incomplete = False
        for material in prepared:
            objects = [o for o in coverage if o['block_id'] == material['block_id']]
            # Read arguments are first-packet navigation, not report content.
            prefetch = {k:v for k,v in material['coverage'].items() if k not in PENDING_READ_KEYS}
            actual = dict(prefetch)
            gaps = material['gaps']
            if material.get('attachment'):
                actual = dict(supplements_coverage[material['attachment']])
                gaps = actual.pop('gaps')
            if objects:
                actual.update(expected_count=len(objects), delivered_count=sum(o['delivery_status'] == 'delivered' for o in objects),
                              pending_count=sum(o['delivery_status'] != 'delivered' for o in objects))
            blocks.append(dict(block_id=material['block_id'], coverage=actual,
                               prefetch_coverage=prefetch, gaps=gaps,
                               withheld=any(material is m for m in withheld)))
        for material in withheld:
            if material.get('attachment'):
                continue
            codes = list(dict.fromkeys(g['code'] for g in material['gaps']))
            # Record blocks stay counted per frozen object above; an attachment
            # packet has no such object, so its omission must be stated here.
            tracked = any(o['block_id'] == material['block_id'] for o in coverage)
            if codes or not tracked:
                label = getattr(BLOCKS.get(material['block_id']), 'label', None) or (
                    '补充资料' if material['block_id'].startswith('supplementation.') else material['block_id'])
                report['gaps'].append(dict(code='record_evidence_missing' if question else 'coverage_incomplete', fact_ids=[],
                    detail=f'{label}未随首条交付' + (f'，准备时有缺口（{"、".join(codes)}）' if codes else '，本次未交给模型')
                        + '，已计入未完成，需按需补读或人工复核'))
                causes['material_gap'] = not question
        for handle, coverage_entry in supplements_coverage.items():
            pending = coverage_entry['pending_count']
            gaps = coverage_entry['gaps']
            if pending != 0 or gaps:
                supplement_incomplete = True
                detail = ('补充资料未读全，扫描范围未知' if pending is None else
                          f'补充资料未读全，尚有 {pending} 条可读原文未完整交付')
                if any(g['code'] in ('supplement_pages_not_ready', 'supplement_parse_not_ready') for g in gaps):
                    detail += '，部分原文未解析'
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], attachment=handle, detail=detail))
        # Neither an empty material denominator nor a free-form summary is a
        # checked submission. Use the actual-send owner and validated output.
        # A complete sent search may support a scoped 'not recorded' result;
        # merely dispatching/searching in host memory grants no such authority.
        verified = any(f.get('record_evidence_status') == 'verified' and f.get('record_refs')
                       for f in report['facts'])
        no_task_delivery = question and not (verified or self._submitted_absence(report, required_coverage))
        original_read_count = self.original_read_count()
        if no_task_delivery or (not question and original_read_count == 0):
            from app.services.check_result_completion import NO_VERIFIABLE_RESULT
            causes['interrupted'] = True
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                detail=('未读取病历原文，' if not original_read_count else '') +
                    NO_VERIFIABLE_RESULT))
        incomplete = any(causes.values())
        report['material_coverage'] = dict(expected_count=len(coverage),
            original_read_count=original_read_count,
            delivered_count=sum(c['delivery_status'] == 'delivered' for c in coverage),
            pending_count=sum(c['delivery_status'] != 'delivered' for c in coverage),
            expected_complete=expected_complete, objects=coverage,
            required_expected_count=len(required_coverage),
            required_delivered_count=sum(c['delivery_status'] == 'delivered' for c in required_coverage),
            required_pending_count=sum(c['delivery_status'] != 'delivered' for c in required_coverage),
            required_expected_complete=required_expected_complete,
            blocks=blocks, navigation_objects=navigation, question_scoped=question or scoped, ledger_mode=self.plan['ledger_mode'],
            stop_reason=stop_reason, interrupted=causes['interrupted'], needs_manual=material_gap or supplement_incomplete)
        if supplements_coverage:
            report['material_coverage']['supplementary_attachments'] = supplements_coverage
        report['ledger_status'] = 'partial' if incomplete else report['ledger_status']
        report['analysis_completion'] = 'partial' if incomplete else 'completed'
        if not scoped and not report['issues'] and not any(r['verdict'] not in ('not_checked', 'class_confirmation_required') for r in rows.values()):
            report['analysis_completion'] = 'not_completed'
        if failed:
            report['analysis_completion'] = 'not_completed'
        if question:
            report['ledger_status'] = 'not_applicable'
            report['analysis_completion'] = 'not_completed' if failed or cut_short or no_task_delivery else 'completed'
        if supplement_incomplete and report['analysis_completion'] == 'completed':
            report['analysis_completion'] = 'partial'
        from app.services.runtime_limit_visibility import safe_completion_blockers
        diagnostic = {}
        blockers = safe_completion_blockers(report, error_target=diagnostic)
        if diagnostic:
            self.steps.append(dict(tool='runtime_limits_error', **diagnostic))
        if blockers and report['analysis_completion'] == 'completed':
            report['analysis_completion'] = 'partial'
        if blockers:
            report['material_coverage']['needs_manual'] = True
        if incomplete:
            reasons = [k for k, hit in causes.items() if hit]
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], reasons=reasons,
                detail=('部分结论依据不足，已逐条降为需人工核对' if set(reasons) <= {'degraded_to_manual', 'class_confirmation'}
                    else '存在未交付原文、未完成检查或预算收尾，需人工复核') + stopped))
        from app.services.patient_record_result_contract import render_report
        from app.services.material_blocks import supplements
        if self.supplement_files:
            checked[supplements.PRIVATE_KEY] = supplements.private_area(self.delivery, self.conn, self.run_id)
        checked['output'] = render_report(report)
        if checked['status'] == 'success':
            self._safe_partial_report = deepcopy(report)
        self.steps.append(dict(step='material_coverage', **report['material_coverage']))
        return checked
