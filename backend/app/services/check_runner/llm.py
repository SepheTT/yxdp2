"""Exact task routing and single tool calls for the generic check runner."""
import json
from dataclasses import dataclass

from app.core.database import fetch_all, fetch_one
from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed
from app.services.llm_registry_service import ResolvedProvider

SCOPE_TASK = 'check_runner_scope_v1'
CELLS_TASK = 'check_runner_cells_v1'
ITEMS_TASK = 'check_runner_items_v1'
MODEL = 'qwen3.8-27b'
TASKS = (SCOPE_TASK, CELLS_TASK, ITEMS_TASK)


def ensure_routes(conn) -> str:
    from app.services.llm_registry_service import _capability_json, seed_task_route_if_missing
    routes = {task: fetch_one(conn, '''SELECT r.model_id,r.capability,m.model_name,m.model_alias,p.api_base
        FROM llm_task_routing r LEFT JOIN llm_model_registry m ON m.model_id=r.model_id
        LEFT JOIN llm_provider p ON p.provider_id=m.provider_id WHERE r.task_name=%s''', (task,))
              for task in TASKS}
    for route in routes.values():
        if route:
            assert_model_allowed(route.get('model_name'), route.get('model_alias'), where='check_runner_existing_route')
            assert_api_base_allowed(route.get('api_base'), where='check_runner_existing_route')
    missing = [task for task, route in routes.items() if route is None]
    if not missing:
        return routes[TASKS[0]]['model_id']
    rows = fetch_all(conn, """SELECT m.model_id,m.model_name,m.model_alias,m.capabilities,p.api_base
        FROM llm_model_registry m JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE m.model_name=%s AND m.status='enabled' AND p.status='enabled' ORDER BY m.model_id""", (MODEL,))
    rows = [r for r in rows if 'chat' in _capability_json(r['capabilities'])]
    if not rows:
        raise ValueError('CHECK_RUNNER_QWEN_NOT_REGISTERED')
    selected = {r['model_id'] for r in routes.values() if r and r['model_id'] in {v['model_id'] for v in rows}}
    if len(rows) > 1 and len(selected) != 1:
        raise ValueError('CHECK_RUNNER_QWEN_AMBIGUOUS')
    target = next((r for r in rows if r['model_id'] in selected), rows[0])
    assert_model_allowed(target['model_name'], target['model_alias'], where='check_runner_route')
    assert_api_base_allowed(target['api_base'], where='check_runner_route')
    for task in missing:
        seed_task_route_if_missing(conn, task_name=task, model_id=target['model_id'], capability='chat',
                                   description='Generic check runner: qwen3.8-27b, thinking disabled, no fallback')
    return target['model_id']


def resolve(conn, task) -> ResolvedProvider:
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route
    if task not in TASKS:
        raise ValueError('CHECK_RUNNER_TASK_UNKNOWN')
    # Workers and CLI calls also ensure their routes before every call.
    ensure_routes(conn)
    target = resolve_provider_for_exact_task_route(conn, task_name=task, capability='chat')
    assert_model_allowed(target.model_name, where='check_runner_model')
    assert_api_base_allowed(target.api_base, where='check_runner_model')
    if target.model_name != MODEL:
        raise ValueError('CHECK_RUNNER_MODEL_MISMATCH')
    return target


@dataclass
class CallResult:
    args: dict
    usage: dict
    logical_call_id: str | None


def call_tool(conn, task, messages, tool, *, source_context, should_continue=None,
              budget_seconds=300, client=None) -> CallResult | None:
    target = resolve(conn, task)
    if client is None:
        from app.llm.client import get_llm_client
        client = get_llm_client()
    response = client.chat_tools_exact(
        task_name=task, resolved=target, messages=messages, tools=[tool],
        source_context=source_context, should_continue=should_continue, budget_seconds=budget_seconds)
    if not isinstance(response, dict) or not isinstance(response.get('tool_calls'), list):
        return None
    for call in response['tool_calls']:
        if not isinstance(call, dict) or call.get('name') != tool['function']['name']:
            continue
        args = call.get('arguments')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                continue
        if isinstance(args, dict):
            usage = response.get('usage')
            return CallResult(args, usage if isinstance(usage, dict) else {}, response.get('logical_call_id'))
    return None
