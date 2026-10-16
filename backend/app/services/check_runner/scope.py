"""Batched scope decisions with one retry for missing units."""
from app.llm.client import LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.check_runner import llm
from app.services.check_runner.model import ScopeDecision, Unit
from app.services.general_run_lifecycle_service import GeneralRunCancelled
from app.services.general_workflow_v2_executors import RunCancelled

SYSTEM = (
    '你是能力执行平台里的“列清单”步骤。平台已把本次材料拆成带编号的条目。'
    '请严格依据用户提供的能力原文，对每个条目给出属于哪些范围（可多个、可为空）。\n'
    'scope_ids 只填写本次提供的范围编号；reason_label 是不超过 8 字的理由短语，'
    '示例：“不在所述范围”“只作参考”“不是检查对象”；reason 是一句话理由。\n'
    '要求：每个条目编号都必须出现且只出现一次，不得遗漏或新增编号；'
    '只依据能力原文与条目内容，不加入原文没有的要求；'
    '拿不准时按原文本意判断并在理由中说明。只通过 submit_units 工具提交。'
)

TOOL = {'type': 'function', 'function': {
    'name': 'submit_units', 'description': '提交逐条范围判断结果。',
    'parameters': {'type': 'object', 'required': ['decisions'], 'properties': {
        'decisions': {'type': 'array', 'items': {
            'type': 'object', 'required': ['unit_id', 'scope_ids', 'reason_label', 'reason'],
            'properties': {
                'unit_id': {'type': 'string'},
                'scope_ids': {'type': 'array', 'items': {'type': 'string'}},
                'reason_label': {'type': 'string', 'minLength': 1, 'maxLength': 8},
                'reason': {'type': 'string'},
            }}}}}}}


def batches(units, limit=40) -> list[list[Unit]]:
    if limit <= 0:
        raise ValueError('check_runner_batch_limit_invalid')
    groups = {}
    for unit in units:
        groups.setdefault(unit.group_id, []).append(unit)
    result, batch = [], []
    for group in groups.values():
        if batch and len(batch) + len(group) > limit:
            result.append(batch)
            batch = []
        if len(group) > limit:
            result.append(group)
        else:
            batch.extend(group)
    if batch:
        result.append(batch)
    return result


def build_messages(batch, scopes, rule_text, groups=()) -> list[dict]:
    # Plain "id | text" lines: the format the stage-0 experiments validated; sources stay host-side.
    scope_lines = '\n'.join(f'{s.scope_id} | {s.text}' for s in scopes if s.mode == 'each')
    unit_lines = '\n'.join(f'{u.unit_id} | {u.text}' for u in batch)
    group_ids = {u.group_id for u in batch}
    context = ''.join('\n\n对象原文：\n' + g.group_id + ' | ' + g.context
                      for g in groups if g.group_id in group_ids and g.context)
    return [{'role': 'system', 'content': SYSTEM},
            {'role': 'user', 'content': '能力原文：\n' + rule_text + '\n\n逐个检查的范围（编号 | 原话）：\n'
             + scope_lines + context + '\n\n条目（编号 | 内容）：\n' + unit_lines}]


def model_call(conn, *, source_context, should_continue=None):
    def call(messages, tool):
        result = llm.call_tool(conn, llm.SCOPE_TASK, messages, tool,
                               source_context=source_context, should_continue=should_continue)
        return result.args if result is not None else None
    return call


def _submit(batch, scopes, rule_text, call, groups=()):
    try:
        result = call(build_messages(batch, scopes, rule_text, groups), TOOL)
    except (LLMCallCancelled, ProviderQuotaExhausted, GeneralRunCancelled, RunCancelled):
        raise
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc) == 'CANCELLED':
            raise
        return None
    if not isinstance(result, dict) or not isinstance(result.get('decisions'), list):
        return None
    return result['decisions']


def _accept(rows, batch, scope_ids, accepted, *, origin):
    allowed = {unit.unit_id for unit in batch}
    for row in rows:
        if not isinstance(row, dict):
            continue
        unit_id = row.get('unit_id')
        if not isinstance(unit_id, str) or unit_id not in allowed or unit_id in accepted:
            continue
        memberships, label, reason = row.get('scope_ids'), row.get('reason_label'), row.get('reason')
        if (not isinstance(memberships, list) or any(not isinstance(s, str) for s in memberships)
                or not isinstance(label, str) or not label.strip() or not isinstance(reason, str)):
            continue
        valid_ids = list(dict.fromkeys(s for s in memberships if s in scope_ids))
        # An over-long label is a display issue, not a reason to discard the judgement.
        accepted[unit_id] = ScopeDecision(unit_id, valid_ids, label.strip()[:8], reason, origin=origin)


def resolve(units, scopes, rule_text, *, call, groups=()) -> list[ScopeDecision]:
    accepted = {}
    grouped = []
    each_scopes = [s for s in scopes if s.mode == 'each']
    for unit in units:
        if unit.group_id is None:
            accepted[unit.unit_id] = ScopeDecision(unit.unit_id, [], '无法归组', '无法归组', origin='host')
        elif not each_scopes:
            accepted[unit.unit_id] = ScopeDecision(unit.unit_id, [], '整组检查', '整组检查', origin='host')
        else:
            grouped.append(unit)
    scope_ids = {s.scope_id for s in each_scopes}
    for batch in batches(grouped):
        rows = _submit(batch, each_scopes, rule_text, call, groups)
        if rows is None:
            continue
        _accept(rows, batch, scope_ids, accepted, origin='model')
        missing = [unit for unit in batch if unit.unit_id not in accepted]
        if missing:
            rows = _submit(missing, each_scopes, rule_text, call, groups)
            if rows is not None:
                _accept(rows, missing, scope_ids, accepted, origin='retry')
    return [accepted[unit.unit_id] if unit.unit_id in accepted else
            ScopeDecision(unit.unit_id, [], '未判断', '未判断', status='pending', origin='host')
            for unit in units]
