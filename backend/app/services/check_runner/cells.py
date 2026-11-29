"""Per-group cell submission, missing-cell retry and host-side citation checks."""
from collections import Counter
from copy import deepcopy
import json
import logging
import re

import httpx
from pydantic import ValidationError

from app.llm.client import LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.check_runner import ledger, llm, tools
from app.services.check_runner.model import LABELS, LEVEL_LABEL, MODEL_CODES, PAIR_STATUS, Cell
from app.services.general_run_lifecycle_service import GeneralRunCancelled
from app.services.general_workflow_v2_executors import RunCancelled

logger = logging.getLogger(__name__)

# Generic references to supplied material; these checks can only downgrade a cell.
BASIS_CLAIM_TERMS = ('依据', '资料', '文献', '指南', '说明书', '规定', '标准')
_MATERIAL = '(?:' + '|'.join(map(re.escape, BASIS_CLAIM_TERMS)) + ')'
# A title alone is not a claim. Require a content predicate, optionally after locators.
_BOOK = (r'《[^《》\n]+》\s*(?:第?[0-9０-９一二三四五六七八九十百千万零〇两]+[条章节表页]\s*)*'
         r'(?:中|内|里|上)?(?:的)?(?:原文|正文|内容|条款)?\s*'
         r'(?:关于[^。！？\n《》]{1,40}?的)?\s*[：:，,]?\s*')
_BASIS_CLAIM = re.compile(
    _MATERIAL + r'(?:中|内|里|上)?(?:的)?(?:原文|正文|内容|条款)?\s*[：:，,]?\s*'
    r'(?:明确|并|曾|也|均|都|尚|仍|已|未|没有|不|无|有|称|'
    r'要求|规定|指出|提到|说明|表明|建议|推荐|支持|显示|记载|标明|列出|提及|写|载明|'
    r'允许|禁止|认为|应|需|必须|可)'
    r'|(?:根据|依据|按照|参照|符合|遵循|基于)[^。！？\n]{0,16}' + _MATERIAL
    + '|' + _BOOK + r'(?:规定|要求|指出|推荐|建议|明确|载明|未要求|没有要求|禁止|允许)'
)
_SOURCE_QUOTE = re.compile(
    r'(?:对象原文|条目原文|用户原文|原文)(?:为|写明|记载|内容为)?\s*[:：]?\s*'
    r'(?:“([^”\n]+)”|「([^」\n]+)」|"([^"\n]+)")')


def _claims_basis(explanation, source_texts):
    # Only exact, explicitly quoted text from cited objects is a restatement.
    # New assertions outside that quote still require basis IDs, even with unit IDs.
    def unquote(match):
        quote = next(part for part in match.groups() if part is not None)
        return '' if any(quote in text for text in source_texts) else match.group()
    return _BASIS_CLAIM.search(_SOURCE_QUOTE.sub(unquote, explanation)) is not None

SYSTEM = (
    '你是能力执行平台里的“填格”步骤。严格按能力原文填写本次列出的每一格，'
    '每格先写 explanation（推理和结论），再填与之一致的 conclusion_code，并给出引用编号。'
    'explanation 要简明：只写关键事实、必要的计算与比较、结论；资料用依据编号指代，不抄原文；一般不超过 80 字。'
    '只用本次编号，不得新增格或编号。'
    '本次提交就是最终结果，一次交齐全部格子；'
    '这一步没有检索工具，不能先交占位再补填。\n'
    '能力原文写明了某种情形怎么判（包括对象没写某信息时怎么处理、哪些情况不推测），就照写的判；'
    '这类口径本身就是判断依据，据此判“问题提示”时引用对应条目编号即可；'
    '不得以“对象里可能有没写出的情况”为由改判“需人工”。\n'
    '没交付给你的资料，不得声称其内容，也不得凭记忆断言资料写了或没写某内容。'
    '“问题提示”至少引用一个本组条目编号或依据编号；命中记录编号也可支撑问题，'
    '其余状态的记录不能单独支撑问题。'
    '作者要求“未见问题也须引资料”的检查项，“未见可疑”必须引至少一个依据编号。'
    '拿不准写“需人工”并说缺什么；不加入能力原文没有的要求。\n'
    '只有因为资料不足而判“需人工”时，才填写可选 need，一句话写清要查的对象'
    '（名称、剂型、条目名等）和方面；不必写文档标题；'
    '对象本身没写的信息（如检查结果、院外情况）不是资料，不填 need。'
    '其他情况不填 need。\n'
    '结论代码：' + '；'.join(f'{code}={LABELS[code]}' for code in MODEL_CODES)
    + '。只通过 submit_cells 工具提交。'
)

TOOL = {'type': 'function', 'function': {
    'name': 'submit_cells', 'description': '提交本组各格的结论及引用编号。',
    'parameters': {'type': 'object', 'required': ['cells'], 'properties': {
        'cells': {'type': 'array', 'items': {
            # Reasoning before the code: models fill fields in this order.
            'type': 'object', 'required': ['check_id', 'target_id', 'explanation',
                                         'conclusion_code', 'unit_ids', 'basis_ids', 'pair_ids'],
            'properties': {
                'check_id': {'type': 'string'},
                'target_id': {'type': 'string'},
                'explanation': {'type': 'string', 'description': '简明，用编号指代资料，一般不超过 80 字。'},
                'conclusion_code': {'type': 'string', 'enum': list(MODEL_CODES),
                                    'description': '与 explanation 的结论一致。'},
                'need': {'type': 'string', 'description': '仅资料不足而需人工时，一句话写清要查的对象（名称、剂型、条目名等）和方面；不必写文档标题；对象本身没写的信息不是资料，不填。'},
                'unit_ids': {'type': 'array', 'items': {'type': 'string'}},
                'basis_ids': {'type': 'array', 'items': {'type': 'string'}},
                'pair_ids': {'type': 'array', 'items': {'type': 'string'}},
            }}}}}}}

# Keep the full-result protocol unchanged for explicit all declarations.
ISSUES_SYSTEM = SYSTEM.replace(
    '每格先写 explanation（推理和结论），再填与之一致的 conclusion_code，并给出引用编号。',
    '只列问题：问题提示或需人工的格放入 findings，先写 explanation（推理和结论），'
    '再填与之一致的 conclusion_code，并给出引用编号。'
    '其余已查无问题的格（包括不适用）只放入 clear，按目标编号列检查项编号，'
    '不写理由、结论或引用。每个应查格必须交到 findings 或 clear，不能漏交。'
    'findings 里每格的 conclusion_code 必须与 explanation 的结论一致。'
).replace('作者要求“未见问题也须引资料”的检查项，“未见可疑”必须引至少一个依据编号。',
          'clear 只表示已查无问题，不需要理由或引用。')
ISSUES_TOOL = deepcopy(TOOL)
_params = ISSUES_TOOL['function']['parameters']
_finding = _params['properties'].pop('cells')
_params['required'] = ['findings', 'clear']
_params['properties'].update(findings=_finding, clear={
    'type': 'object', 'description': '已查无问题（含不适用）的格：目标编号对应检查项编号列表，只写编号。',
    'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}})
ISSUES_TOOL['function']['description'] = '一次交齐：问题提示或需人工放 findings，已查无问题只在 clear 列编号。'


def _group_units(group, units):
    members = set(group.unit_ids)
    return [unit for unit in units if unit.unit_id in members and unit.group_id == group.group_id]


def _group_pairs(group, pairs):
    return [pair for pair in pairs if pair.group_id == group.group_id]


def build_messages(group, units, check_items, scopes, decisions, expected, basis, pairs,
                   rule_text, *, result_scope='issues') -> list[dict]:
    local_units = _group_units(group, units)
    unit_ids = {unit.unit_id for unit in local_units}
    checks = {check.check_id: check for check in check_items}
    by_scope = {scope.scope_id: scope for scope in scopes}
    unit_lines = '\n'.join(f'{unit.unit_id} | {unit.text}' for unit in local_units)
    cell_lines = []
    for check_id, target_id in expected:
        check = checks[check_id]
        scope = by_scope[check.scope_id]
        requirement = '未见可疑必须引用依据编号' if result_scope == 'all' and check.no_concern_requires_basis else ''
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
            + ('\n\n对象原文：\n' + group.context if group.context else '')
            + '\n\n条目（编号 | 内容）：\n' + unit_lines
            + '\n\n要填的格（检查项编号 | 名称 | 原话 | 范围 | 目标）：\n' + '\n'.join(cell_lines)
            + '\n范围判断（条目编号 | 范围编号 | 状态 | 理由）：\n' + decision_lines
            + '\n\n依据条（编号 | 标题 | 小节 | 页码 | 正文）：\n' + basis_lines
            + '\n\n相互作用记录（命中展开，其余按状态计数）：\n' + '\n'.join(pair_lines))
    return [{'role': 'system', 'content': ISSUES_SYSTEM if result_scope == 'issues' else SYSTEM},
            {'role': 'user', 'content': body}]


def model_call(conn, *, source_context, should_continue=None):
    def call(messages, tool):
        result = llm.call_tool(conn, llm.CELLS_TASK, messages, tool,
                               source_context=source_context, should_continue=should_continue)
        return result.args if result is not None else None
    return call


def _failure_reason(exc):
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return 'timeout'
    if isinstance(exc, httpx.HTTPError):
        return 'provider_error'
    if isinstance(exc, (json.JSONDecodeError, ValidationError)):
        return 'tool_output_invalid'
    return 'unknown'


# One malformed or interrupted reply should not fail every cell of an object.
RETRYABLE_FAILURES = ('timeout', 'provider_error', 'tool_output_invalid')


def _submit(messages, call, *, stage, result_scope='issues'):
    rows, reason = _submit_once(messages, call, stage=stage, result_scope=result_scope)
    if reason in RETRYABLE_FAILURES:
        rows, reason = _submit_once(messages, call, stage=stage, result_scope=result_scope)
    return rows, reason


def _submit_once(messages, call, *, stage, result_scope='issues'):
    event = ('check_runner_supplement_rejudge_failed' if stage == 'supplement'
             else 'check_runner_cells_call_failed')
    try:
        result = call(messages, ISSUES_TOOL if result_scope == 'issues' else TOOL)
    except (LLMCallCancelled, ProviderQuotaExhausted, GeneralRunCancelled, RunCancelled):
        raise
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc) == 'CANCELLED':
            raise
        reason = _failure_reason(exc)
        # Never log exception text/traceback: provider errors can contain request data.
        logger.warning('%s stage=%s reason_code=%s error_type=%s',
                       event, stage, reason, type(exc).__name__)
        return None, reason
    valid = isinstance(result, dict) and (
        isinstance(result.get('findings'), list) and isinstance(result.get('clear'), dict)
        if result_scope == 'issues' else isinstance(result.get('cells'), list))
    if not valid:
        logger.warning('%s stage=%s reason_code=tool_output_invalid', event, stage)
        return None, 'tool_output_invalid'
    return (result if result_scope == 'issues' else result['cells']), None


def _validate_sources(cell, check, units_by_id, basis_ids, pairs):
    unresolved = (not set(cell.unit_ids).issubset(units_by_id)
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
    elif cell.code != 'manual_required' and not cell.basis_ids and _claims_basis(
            cell.explanation, [units_by_id[ref].text for ref in cell.unit_ids]):
        gap, prefix = 'basis_claim_unsupported', '【待人工核对】资料内容断言缺少依据编号：'
    else:
        return
    cell.code, cell.gap = 'manual_required', gap
    cell.explanation = prefix + cell.explanation


def run_group(group, units, check_items, scopes, decisions, expected, basis, pairs,
              rule_text, *, call, kb_search=None, supplement_stats=None,
              basis_gaps=None, warnings=None, result_scope='issues', display=None) -> dict[tuple, Cell]:
    from app.services.result_display import display_instruction
    rule_text += display_instruction(display)
    if notices := (basis_gaps or {}).get('source_notices'):
        rule_text += '\n\n参考资料核对提示\n' + '\n'.join(
            f'{unit_id} | {notice}' for unit_id, values in notices.items() for notice in values)
        rule_text += '\n请保留可核原文。受影响部分尚未核实，不能据此认定原文没有记载。'
    stats = dict(triggered_cells=0, added_basis=0, changed_cells=0, rejudge_failed_calls=0,
                 ref_followed=0, ref_added=0)
    if supplement_stats is not None:
        supplement_stats.update(stats)
    if not expected:
        return {}
    messages = build_messages(group, units, check_items, scopes, decisions, expected,
                              basis, pairs, rule_text, result_scope=result_scope)
    accept = ledger.accept_issues if result_scope == 'issues' else ledger.accept
    rows, failure_reason = _submit(messages, call, stage='initial', result_scope=result_scope)
    if rows is None:
        return ledger.finalize(expected, {}, gap_for_missing='call_failed',
                               failure_reason_for_missing=failure_reason)
    accepted, missing = accept(expected, rows)
    gap_for_missing = 'not_submitted'
    if missing:
        messages = build_messages(group, units, check_items, scopes, decisions, missing,
                                  basis, pairs, rule_text, result_scope=result_scope)
        rows, failure_reason = _submit(messages, call, stage='retry', result_scope=result_scope)
        if rows is None:
            gap_for_missing = 'call_failed'
        else:
            retried, _ = accept(missing, rows)
            for cell in retried.values():
                cell.origin = 'retry'
            accepted.update(retried)
    checks = {check.check_id: check for check in check_items}
    units_by_id = {unit.unit_id: unit for unit in _group_units(group, units)}
    basis_ids = {item.basis_id for item in basis}
    # Aggregate counts do not deliver individual record IDs; only expanded hits do.
    pair_by_id = {pair.pair_id: pair for pair in _group_pairs(group, pairs) if pair.status == 'hit'}
    for cell in accepted.values():
        if result_scope != 'issues' or cell.code != 'no_concern':
            _validate_sources(cell, checks[cell.check_id], units_by_id, basis_ids, pair_by_id)
    pending = [key for key, cell in accepted.items()
               if cell.code == 'manual_required' and not cell.gap and cell.need]
    if pending and kb_search is not None:
        from app.services.check_runner import basis as basis_service
        stats['triggered_cells'] = len(pending)
        # The need already names the object (the prompt asks for it); appending a bound
        # column can add a whole free-text record and push the target row out of the results.
        queries = [(key[0], key[1], re.sub(r'《[^》]*》', '', accepted[key].need).strip()) for key in pending]
        added = basis_service.supplement(queries, basis, kb_search,
            truncated_ids=(basis_gaps or {}).get('truncated', ()), ref_stats=stats, warnings=warnings)
        stats['added_basis'] = len(added)
        if added:
            basis.extend(added)
            messages = build_messages(group, units, check_items, scopes, decisions, pending,
                                      basis, pairs, rule_text, result_scope=result_scope)
            messages[1]['content'] += ('\n\n这是补查后的重判，仅重判本次列出的格子；依据条包含原依据和新增依据。'
                + '\n待补资料：\n' + '\n'.join(
                    f'{key[0]} | {key[1]} | {accepted[key].need}' for key in pending))
            rows, rejudge_failure = _submit(messages, call, stage='supplement', result_scope=result_scope)
            if rows is None:
                stats['rejudge_failed_calls'] += 1
                for key in pending:
                    accepted[key].failure_reason = rejudge_failure
            else:
                revised, _ = accept(pending, rows)
                basis_ids = {item.basis_id for item in basis}
                for key, cell in revised.items():
                    if result_scope != 'issues' or cell.code != 'no_concern':
                        _validate_sources(cell, checks[cell.check_id], units_by_id, basis_ids, pair_by_id)
                    cell.origin = 'supplement'
                    stats['changed_cells'] += cell.code != accepted[key].code
                    accepted[key] = cell
    if supplement_stats is not None:
        supplement_stats.update(stats)
    return ledger.finalize(expected, accepted, gap_for_missing=gap_for_missing,
                           failure_reason_for_missing=failure_reason)
