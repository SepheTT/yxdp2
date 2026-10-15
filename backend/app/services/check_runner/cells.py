"""Per-group cell submission, missing-cell retry and host-side citation checks."""
from collections import Counter
import re

from app.llm.client import LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.check_runner import ledger, llm, tools
from app.services.check_runner.model import CODES, LABELS, LEVEL_LABEL, PAIR_STATUS, Cell
from app.services.general_run_lifecycle_service import GeneralRunCancelled
from app.services.general_workflow_v2_executors import RunCancelled

# Generic references to supplied material; these checks can only downgrade a cell.
BASIS_CLAIM_TERMS = ('依据', '资料', '文献', '指南', '说明书', '规定', '标准')
_MATERIAL = '(?:' + '|'.join(map(re.escape, BASIS_CLAIM_TERMS)) + ')'
_BASIS_CLAIM = re.compile(
    _MATERIAL + r'(?:中|内|里|上)?(?:的)?(?:原文|正文|内容|条款)?\s*[：:，,]?\s*'
    r'(?:明确|并|曾|也|均|都|尚|仍|已|未|没有|不|无|有|称|'
    r'要求|规定|指出|提到|说明|表明|建议|推荐|支持|显示|记载|标明|列出|提及|写|载明|'
    r'允许|禁止|认为|应|需|必须|可)'
    r'|(?:根据|依据|按照|参照|符合|遵循|基于)[^。！？\n]{0,16}' + _MATERIAL
)

SYSTEM = (
    '你是能力执行平台里的“填格”步骤。严格按能力原文填写本次列出的每一格，'
    '每格写明 conclusion_code、explanation 和引用编号。只用本次编号，不得新增格或编号。\n'
    '没交付给你的资料，不得声称其内容，也不得凭记忆断言资料写了或没写某内容。'
    '“问题提示”至少引用一个本组条目编号或依据编号；命中记录编号也可支撑问题，'
    '其余状态的记录不能单独支撑问题。'
    '作者要求“未见问题也须引资料”的检查项，“未见可疑”必须引至少一个依据编号。'
    '拿不准写“需人工”并说缺什么；不加入能力原文没有的要求。\n'
    '结论代码：' + '；'.join(f'{code}={LABELS[code]}' for code in CODES)
    + '。只通过 submit_cells 工具提交。'
)

TOOL = {'type': 'function', 'function': {
    'name': 'submit_cells', 'description': '提交本组各格的结论及引用编号。',
    'parameters': {'type': 'object', 'required': ['cells'], 'properties': {
        'cells': {'type': 'array', 'items': {
            'type': 'object', 'required': ['check_id', 'target_id', 'conclusion_code',
                                         'explanation', 'unit_ids', 'basis_ids', 'pair_ids'],
            'properties': {
                'check_id': {'type': 'string'},
                'target_id': {'type': 'string'},
                'conclusion_code': {'type': 'string', 'enum': list(CODES)},
                'explanation': {'type': 'string'},
                'unit_ids': {'type': 'array', 'items': {'type': 'string'}},
                'basis_ids': {'type': 'array', 'items': {'type': 'string'}},
                'pair_ids': {'type': 'array', 'items': {'type': 'string'}},
            }}}}}}}


def _group_units(group, units):
    members = set(group.unit_ids)
    return [unit for unit in units if unit.unit_id in members and unit.group_id == group.group_id]


def _group_pairs(group, pairs):
    return [pair for pair in pairs if pair.group_id == group.group_id]


def build_messages(group, units, check_items, scopes, decisions, expected, basis, pairs,
                   rule_text) -> list[dict]:
    local_units = _group_units(group, units)
    unit_ids = {unit.unit_id for unit in local_units}
    checks = {check.check_id: check for check in check_items}
    by_scope = {scope.scope_id: scope for scope in scopes}
    unit_lines = '\n'.join(f'{unit.unit_id} | {unit.text}' for unit in local_units)
    cell_lines = []
    for check_id, target_id in expected:
        check = checks[check_id]
        scope = by_scope[check.scope_id]
        requirement = '未见可疑必须引用依据编号' if check.no_concern_requires_basis else ''
        cell_lines.append(f'{check_id} | {check.label} | {check.instruction} | '
                          f'范围：{scope.scope_id} | {scope.text} | {scope.mode} | '
                          f'依赖范围：{scope.requires or ""} | '
                          f'目标：{target_id} | {requirement}')
    decision_lines = '\n'.join(
        f'{d.unit_id} | {", ".join(d.scope_ids)} | {d.status} | {d.reason_label} | {d.reason}'
        for d in decisions if d.unit_id in unit_ids)
    basis_lines = '\n'.join(
        f'{b.basis_id} | {b.title} | {b.section if b.section is not None else ""} | '
        f'{b.page_no if b.page_no is not None else ""} | {b.text}' for b in basis)
    pair_lines, counts = [], Counter()
    for pair in _group_pairs(group, pairs):
        if pair.status == 'hit':
            level = LEVEL_LABEL.get(pair.level, LEVEL_LABEL['Unknown'])
            pair_lines.append(f'{pair.pair_id} | {pair.check_id} | {pair.unit_a} | {pair.unit_b}'
                              f' | {PAIR_STATUS[pair.status]} | {level} | {pair.mechanism or ""}')
        else:
            counts[pair.status] += 1
    pair_lines.extend(f'{PAIR_STATUS[status]} | {count}' for status, count in counts.items())
    modules = dict.fromkeys(module for check_id in dict.fromkeys(k[0] for k in expected)
                            for module in checks[check_id].tools)
    pair_lines.extend(tools.PAIR_NOTICE[module] for module in modules if module in tools.PAIR_NOTICE)
    body = ('能力原文：\n' + rule_text + '\n\n本组：\n' + group.group_id + ' | ' + group.label
            + '\n\n条目（编号 | 内容）：\n' + unit_lines
            + '\n\n要填的格（检查项编号 | 名称 | 原话 | 范围 | 目标）：\n' + '\n'.join(cell_lines)
            + '\n范围判断（条目编号 | 范围编号 | 状态 | 理由）：\n' + decision_lines
            + '\n\n依据条（编号 | 标题 | 小节 | 页码 | 正文）：\n' + basis_lines
            + '\n\n相互作用记录（命中展开，其余按状态计数）：\n' + '\n'.join(pair_lines))
    return [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': body}]


def model_call(conn, *, source_context, should_continue=None):
    def call(messages, tool):
        result = llm.call_tool(conn, llm.CELLS_TASK, messages, tool,
                               source_context=source_context, should_continue=should_continue)
        return result.args if result is not None else None
    return call


def _submit(messages, call):
    try:
        result = call(messages, TOOL)
    except (LLMCallCancelled, ProviderQuotaExhausted, GeneralRunCancelled, RunCancelled):
        raise
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc) == 'CANCELLED':
            raise
        return None
    if not isinstance(result, dict) or not isinstance(result.get('cells'), list):
        return None
    return result['cells']


def _validate_sources(cell, check, unit_ids, basis_ids, pairs):
    unresolved = (not set(cell.unit_ids).issubset(unit_ids)
                  or not set(cell.basis_ids).issubset(basis_ids)
                  or not set(cell.pair_ids).issubset(pairs))
    if cell.code == 'issue' and not (cell.unit_ids or cell.basis_ids
                                   or any(pairs[p].status == 'hit' for p in cell.pair_ids if p in pairs)):
        unresolved = True
    if unresolved:
        gap, prefix = 'source_unresolved', '【待人工核对】引用编号对不上：'
    elif cell.code == 'no_concern' and check.no_concern_requires_basis and not cell.basis_ids:
        gap, prefix = 'basis_required', '【待人工核对】未引用要求的依据：'
    # A cell already left to manual review may say what material is missing ("依据不足").
    elif cell.code != 'manual_required' and not cell.basis_ids and _BASIS_CLAIM.search(cell.explanation):
        gap, prefix = 'basis_claim_unsupported', '【待人工核对】资料内容断言缺少依据编号：'
    else:
        return
    cell.code, cell.gap = 'manual_required', gap
    cell.explanation = prefix + cell.explanation


def run_group(group, units, check_items, scopes, decisions, expected, basis, pairs,
              rule_text, *, call) -> dict[tuple, Cell]:
    if not expected:
        return {}
    messages = build_messages(group, units, check_items, scopes, decisions, expected,
                              basis, pairs, rule_text)
    rows = _submit(messages, call)
    if rows is None:
        return ledger.finalize(expected, {}, gap_for_missing='call_failed')
    accepted, missing = ledger.accept(expected, rows)
    gap_for_missing = 'not_submitted'
    if missing:
        messages = build_messages(group, units, check_items, scopes, decisions, missing,
                                  basis, pairs, rule_text)
        rows = _submit(messages, call)
        if rows is None:
            gap_for_missing = 'call_failed'
        else:
            retried, _ = ledger.accept(missing, rows)
            for cell in retried.values():
                cell.origin = 'retry'
            accepted.update(retried)
    checks = {check.check_id: check for check in check_items}
    unit_ids = {unit.unit_id for unit in _group_units(group, units)}
    basis_ids = {item.basis_id for item in basis}
    # Aggregate counts do not deliver individual record IDs; only expanded hits do.
    pair_by_id = {pair.pair_id: pair for pair in _group_pairs(group, pairs) if pair.status == 'hit'}
    for cell in accepted.values():
        _validate_sources(cell, checks[cell.check_id], unit_ids, basis_ids, pair_by_id)
    return ledger.finalize(expected, accepted, gap_for_missing=gap_for_missing)
