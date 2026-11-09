"""Synthetic probe/capacity fixtures only; never a live approval or model caller."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

MESSAGES = [dict(role='system', content='Return JSON with one integer answer.'),
            dict(role='user', content='Check by two methods: (37*29-17*13)*7+31*19. Answer only.')]

def payloads(model):
    from app.services.packet_v2_capacity import _request_options
    result = []
    for name, thinking, budget in [('disabled', 'disabled', None), ('budget_32', 'enabled', 32),
                                    ('budget_128', 'enabled', 128)]:
        cfg = dict(thinking=thinking, thinking_budget=budget)
        options = _request_options(dict(thinking_transport='top_level_enable_thinking'), cfg)
        result.append((name, dict(model=model, messages=deepcopy(MESSAGES), stream=False,
            temperature=0.3, top_p=0.95, max_tokens=32, **options)))
    return result

def prompt_bound(payload):
    # Tiny synthetic-only byte upper bound plus wrappers. This is NOT the
    # production packet count contract (which keeps its own +2048 margin).
    return math.ceil(1.02 * (len(json.dumps(payload['messages'], separators=(',', ':'),
                                           ensure_ascii=False).encode()) + 64)) + 64

def validate_bound(document, route, variants):
    """A small request cannot itself establish the unknown bound it depends on."""
    if document.get('schema_version') != 'synthetic-probe-relay-bound/v1' or document.get('route') != route:
        raise ValueError('reviewed_relay_bound_route_mismatch')
    cap = document.get('total_output_bound_tokens')
    if type(cap) is not int or cap < 160 or not document.get('reviewed_by'):
        raise ValueError('reviewed_relay_total_output_bound_required')
    evidence = Path(document.get('evidence_path') or '')
    if not evidence.is_file() or hashlib.sha256(evidence.read_bytes()).hexdigest() != document.get('evidence_sha256'):
        raise ValueError('reviewed_relay_bound_evidence_required')
    ceiling = sum(prompt_bound(p) + cap for _, p in variants)
    if ceiling >= 3000:
        raise ValueError('probe_hard_bound_not_below_3000')
    return cap, ceiling

def metrics(name, status, body, payload):
    from app.services.packet_v2_capacity import response_thinking_metadata
    if not isinstance(body, dict):
        body = {}
    usage = body.get('usage') if isinstance(body.get('usage'), dict) else {}
    choices = body.get('choices')
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = first.get('message') if isinstance(first.get('message'), dict) else {}
    meta = response_thinking_metadata(dict(usage=usage, choices=[dict(first, message=message)] if first else []))
    integer = lambda value: value if type(value) is int and value >= 0 else None
    p, c, t = (integer(usage.get(k)) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens'))
    reasoning = meta['reasoning_tokens']
    visible = c - reasoning if c is not None and reasoning is not None and reasoning <= c else None
    finish = first.get('finish_reason')
    return dict(variant=name, http_status=status, enable_thinking=payload['enable_thinking'],
        thinking_budget=payload.get('thinking_budget'), max_tokens=payload['max_tokens'],
        prompt_tokens=p, completion_tokens=c, reasoning_tokens=reasoning, visible_tokens=visible,
        reported_total_tokens=t, accounted_tokens=p+c if p is not None and c is not None else None,
        usage_consistent=t == p+c if all(x is not None for x in (p,c,t)) else None,
        completion_exceeds_max_tokens=c > payload['max_tokens'] if c is not None else None,
        reasoning_exceeds_requested_budget=(reasoning > payload['thinking_budget'])
            if reasoning is not None and payload.get('thinking_budget') is not None else None,
        finish_reason=finish if finish in ('stop','length','tool_calls','content_filter') else None,
        reasoning_present=meta['reasoning_present'], inline_reasoning_present=meta['inline_reasoning_present'],
        response_schema_valid=meta['response_schema_valid'])

def classify(records):
    enabled = [r for r in records if r['enable_thinking']]
    if any(r['http_status'] != 200 for r in records):
        return 'http_or_transport_failed'
    if any(r['reasoning_exceeds_requested_budget'] for r in enabled):
        return 'requested_cap_exceeded_or_bucketed'
    if len(enabled) != 2 or any(r['reasoning_tokens'] is None for r in enabled):
        return 'unverified_missing_reasoning_usage_or_pair'
    if 0 < enabled[0]['reasoning_tokens'] <= 32 < enabled[1]['reasoning_tokens'] <= 128:
        return 'observed_budget_effect_on_short_pair_not_physical_guarantee'
    return 'within_requested_caps_insufficient_budget_pressure'

CAPACITY = {'source': 'synthetic-test-capacity',
 'output_tokens': 16384,
 'accepted_input_tokens': 191239,
 'effective_input_tokens': 100000,
 'packet_v2': {'context_window_tokens': 1000000,
               'engineering_input_cap': 100000,
               'max_tokens_semantics': 'visible_output',
               'total_output_limit_tokens': None,
               'thinking_output_limit_tokens': 262144,
               'output_bound_source': 'synthetic-only-not-approved',
               'thinking_budget_max_tokens': None,
               'thinking_budget_transport': 'unsupported',
               'chat_template_identity': 'synthetic-only/v1',
               'tokenizer_sha256': None,
               'temperature_range': [0.3, 0.3],
               'top_p_range': [0.95, 0.95],
               'thinking_modes': ['enabled', 'disabled'],
               'thinking_transport': 'top_level_enable_thinking',
               'authoring_defaults': {'temperature': 0.3,
                                      'top_p': 0.95,
                                      'thinking': 'enabled',
                                      'thinking_budget': None,
                                      'max_tokens': 16384,
                                      'output_reserve_tokens': None,
                                      'concurrency': 1,
                                      'total_token_limit': 1000000,
                                      'stage_token_limit': None,
                                      'authorized_batch_token_limit': None,
                                      'tokenizer': None,
                                      'narrative_preparation': {'thinking': 'disabled',
                                                                'thinking_budget': None,
                                                                'max_tokens': 8192,
                                                                'output_reserve_tokens': None,
                                                                'material_serialized_char_cap': 20000}}}}
LEGACY_CAPACITY = {k: deepcopy(v) for k, v in CAPACITY.items() if k != "packet_v2"}
BOUND = dict(schema_version="synthetic-probe-relay-bound/v1", route={"model_id": "synthetic"}, total_output_bound_tokens=None)
