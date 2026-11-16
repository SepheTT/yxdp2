"""One route-approved, immutable capacity/parameter contract for packet v2.

No route metadata is inferred from a model name. This is a v2 admission owner;
legacy runtimes keep their existing capacity and character estimators.
"""
from copy import deepcopy
from typing import Literal

from pydantic import Field, model_validator
from app.services.per_check_packet_contract import ContentModel, digest
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.packet_tokenizer_assets import COUNT_POLICY, PlatformTokenizerReference, resolve_tokenizer_asset
from app.llm.chat_messages import normalize_chat_messages

MARGIN_POLICY = 'ceil-1.02-plus-2048/v1'


class RoutePolicy(ContentModel):
    # Platform-owned defaults for newly authored v2 versions. Existing versions
    # keep their saved runtime; absent metadata never grants authoring approval.
    authoring_defaults: dict | None = None
    context_window_tokens: int = Field(gt=0)
    engineering_input_cap: int | None = Field(default=None, gt=0)
    max_tokens_semantics: Literal['total_output', 'visible_output']
    total_output_limit_tokens: int | None = Field(default=None, gt=0)
    thinking_output_limit_tokens: int | None = Field(default=None, gt=0)
    output_bound_source: str | None = Field(default=None, min_length=1)
    thinking_budget_max_tokens: int | None = Field(default=None, gt=0)
    thinking_budget_transport: Literal['top_level_thinking_budget', 'unsupported'] | None = None
    chat_template_identity: str = Field(min_length=1)
    tokenizer_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    platform_tokenizer: PlatformTokenizerReference | None = None
    temperature_range: list[float] = Field(min_length=2, max_length=2)
    top_p_range: list[float] = Field(min_length=2, max_length=2)
    thinking_modes: list[Literal['enabled', 'disabled']]
    thinking_transport: Literal['chat_template_kwargs', 'top_level_enable_thinking', 'unsupported']

    @model_validator(mode='after')
    def supported(self):
        if self.authoring_defaults is not None:
            from app.services.packet_v2_contract import approved_generation_defaults
            self.authoring_defaults = approved_generation_defaults(self.authoring_defaults)
        reference = self.platform_tokenizer.model_dump() if self.platform_tokenizer is not None else None
        if reference is not None:
            if (reference['sha256'] != self.tokenizer_sha256
                    or reference['chat_template_identity'] != self.chat_template_identity
                    or reference['count_policy'] != COUNT_POLICY):
                raise ValueError('packet_route_tokenizer_not_approved')
        if self.authoring_defaults is not None:
            default_tokenizer = self.authoring_defaults.get('tokenizer')
            if ((reference is not None or (default_tokenizer or {}).get('source') == 'platform_asset/v1')
                    and default_tokenizer != reference):
                raise ValueError('packet_authoring_tokenizer_not_approved')
        a,b = self.temperature_range
        c,d = self.top_p_range
        if not (0 <= a <= b <= 2 and 0 < c <= d <= 1) or not self.thinking_modes:
            raise ValueError('packet_generation_policy_invalid')
        if (self.max_tokens_semantics == 'visible_output' and self.total_output_limit_tokens is None
                and self.thinking_output_limit_tokens is None):
            raise ValueError('packet_total_output_bound_required')
        if self.thinking_output_limit_tokens is not None and not self.output_bound_source:
            raise ValueError('packet_output_bound_source_required')
        if self.thinking_budget_transport not in (None, 'unsupported') and (not self.thinking_budget_max_tokens or not self.output_bound_source):
            raise ValueError('packet_thinking_budget_policy_invalid')
        return self


def freeze_capacity(target, runtime):
    from app.services.runtime_limits import validate_capacity
    capacity = validate_capacity(getattr(getattr(target, 'resolved', target), 'model_capacity', None))
    if not capacity or not capacity.get('packet_v2'):
        raise ValueError('packet_approved_route_capacity_required')
    policy = RoutePolicy.model_validate(capacity['packet_v2']).model_dump()
    from app.services.packet_v2_contract import RuntimeConfig
    cfg = RuntimeConfig.model_validate(runtime).model_dump()
    tokenizer = cfg.get('tokenizer')
    if tokenizer and tokenizer['sha256'] != policy.get('tokenizer_sha256'):
        raise ValueError('packet_route_tokenizer_not_approved')
    platform_reference = tokenizer if tokenizer and tokenizer.get('source') == 'platform_asset/v1' else None
    if platform_reference is not None:
        if platform_reference != policy.get('platform_tokenizer'):
            raise ValueError('packet_route_tokenizer_not_approved')
        resolve_tokenizer_asset(platform_reference)
    if (not policy['temperature_range'][0] <= cfg['temperature'] <= policy['temperature_range'][1]
            or not policy['top_p_range'][0] <= cfg['top_p'] <= policy['top_p_range'][1]
            or cfg['thinking'] not in policy['thinking_modes'] or policy['thinking_transport'] == 'unsupported'):
        raise ValueError('packet_generation_parameter_unsupported')
    if cfg['max_tokens'] > capacity['output_tokens']:
        raise ValueError('packet_output_capacity_insufficient')
    thinking_budget = cfg.get('thinking_budget')
    if thinking_budget is not None and (cfg['thinking'] != 'enabled'
            or policy.get('thinking_budget_transport') in (None, 'unsupported')
            or thinking_budget > (policy.get('thinking_budget_max_tokens') or 0)):
        raise ValueError('packet_thinking_budget_unsupported')
    thinking_bound = (thinking_budget if thinking_budget is not None else policy.get('thinking_output_limit_tokens'))
    if policy['max_tokens_semantics'] == 'total_output':
        total_bound = cfg['max_tokens']
    elif policy.get('thinking_output_limit_tokens') is not None:
        total_bound = cfg['max_tokens'] + (thinking_bound if cfg['thinking'] == 'enabled' else 0)
    else:
        total_bound = policy['total_output_limit_tokens']
    reserve = cfg.get('output_reserve_tokens') or total_bound
    if (reserve < total_bound or reserve > (capacity['output_tokens'] if policy['max_tokens_semantics'] == 'total_output'
            else max(total_bound, policy.get('total_output_limit_tokens') or 0))):
        raise ValueError('packet_output_reserve_invalid')
    budgets = [policy['context_window_tokens']-reserve, capacity['accepted_input_tokens'], capacity['effective_input_tokens']]
    if policy.get('engineering_input_cap') is not None:
        budgets.append(policy.get('engineering_input_cap'))
    if min(budgets) <= 0:
        raise ValueError('packet_input_capacity_insufficient')
    result = dict(schema_version='packet-capacity/v1', context_window_tokens=policy['context_window_tokens'],
        route_input_limit=min(capacity['accepted_input_tokens'], capacity['effective_input_tokens']),
        output_capability_tokens=capacity['output_tokens'], output_reserve_tokens=reserve,
        max_tokens_semantics=policy['max_tokens_semantics'], total_output_limit_tokens=policy.get('total_output_limit_tokens'),
        engineering_input_cap=policy.get('engineering_input_cap'), input_budget=min(budgets),
        generation_params={k:cfg[k] for k in ('temperature','top_p','max_tokens','thinking')},
        request_options=_request_options(policy, cfg), chat_template_identity=policy['chat_template_identity'],
        tokenizer_identity=tokenizer['sha256'] if tokenizer else 'utf8-byte-upper/v1',
        count_policy=COUNT_POLICY, margin_policy=MARGIN_POLICY, wrapper_token_allowance=64,
        capacity_source=capacity.get('source'), approved_policy=policy)
    if policy.get('thinking_output_limit_tokens') is not None:
        result.update(total_output_limit_tokens=total_bound,
            thinking_output_bound_tokens=thinking_bound if cfg['thinking'] == 'enabled' else 0,
            output_bound_source=policy['output_bound_source'])
    if thinking_budget is not None:
        result['generation_params']['thinking_budget'] = thinking_budget
    if platform_reference is not None:
        result['tokenizer_reference'] = deepcopy(platform_reference)
    return result


def _request_options(policy, cfg):
    # The transport shape is approved with the route, not silently inferred at
    # send time. Preserve the baseline JSON/think-split request byte for byte.
    options = dict(response_format=dict(type='json_object'),extra_body=dict(reasoning_split=True))
    if policy['thinking_transport'] == 'chat_template_kwargs':
        options['chat_template_kwargs'] = dict(enable_thinking=cfg['thinking'] == 'enabled')
    elif policy['thinking_transport'] == 'top_level_enable_thinking':
        options['enable_thinking'] = cfg['thinking'] == 'enabled'
    if cfg.get('thinking_budget') is not None:
        options['thinking_budget'] = cfg['thinking_budget']
    return options


def response_thinking_metadata(body):
    """Only returned shape and counts; missing usage is never reported as zero."""
    from app.llm.registry_runtime import describe_chat_completion_response
    meta = describe_chat_completion_response(body)
    usage = body.get('usage') or {} if isinstance(body, dict) else {}
    details = usage.get('completion_tokens_details') or {}
    tokens = details.get('reasoning_tokens', usage.get('reasoning_tokens')) if isinstance(details, dict) else None
    tokens = tokens if type(tokens) is int and tokens >= 0 else None
    choices = body.get('choices') or [] if isinstance(body, dict) else []
    message = choices[0].get('message') or {} if choices and isinstance(choices[0], dict) else {}
    content = message.get('content')
    inline = isinstance(content, str) and any(part.split('</think>', 1)[0].strip()
        for part in content.split('<think>')[1:])
    return dict(reasoning_present=meta['reasoning_present'], reasoning_chars=meta['reasoning_length'],
        reasoning_tokens=tokens, inline_reasoning_present=bool(inline), response_schema_valid=meta['response_schema_valid'],
        returned_reasoning_absent=meta['response_schema_valid'] and not meta['reasoning_present'] and not inline and tokens in (None, 0))


def count_request(frozen, messages):
    from app.services.packet_v2_input import input_upper
    messages = normalize_chat_messages(messages)
    cap = frozen['capacity_contract']
    if cap['count_policy'] != COUNT_POLICY or cap['margin_policy'] != MARGIN_POLICY or cap['wrapper_token_allowance'] != 64:
        raise ValueError('packet_count_policy_unsupported')
    tokenizer = frozen.get('tokenizer_artifact')
    reference = cap.get('tokenizer_reference')
    if reference is not None:
        if (reference != frozen['runtime_config'].get('tokenizer')
                or reference != cap['approved_policy'].get('platform_tokenizer')
                or reference['chat_template_identity'] != cap['chat_template_identity']
                or reference['count_policy'] != cap['count_policy']
                or tokenizer != resolve_tokenizer_asset(reference)):
            raise ValueError('packet_count_tokenizer_changed')
    elif ((tokenizer or {}).get('reference') is not None
            or (frozen.get('runtime_config', {}).get('tokenizer') or {}).get('source') == 'platform_asset/v1'):
        raise ValueError('packet_count_tokenizer_changed')
    identity = tokenizer['sha256'] if tokenizer else 'utf8-byte-upper/v1'
    if identity != cap['tokenizer_identity']:
        raise ValueError('packet_count_tokenizer_changed')
    upper = input_upper(messages, tokenizer)
    return dict(schema_version='packet-count/v1', messages_hash=digest(messages), capacity_hash=digest(cap),
        tokenizer_identity=identity,
        chat_template_identity=cap['chat_template_identity'], count_policy=cap['count_policy'], margin_policy=cap['margin_policy'],
        input_upper_tokens=upper, output_reserve_tokens=cap['output_reserve_tokens'], reserved_tokens=upper+cap['output_reserve_tokens'])


def admit_count(capacity, receipt):
    if receipt['input_upper_tokens'] > capacity['input_budget']:
        raise ToolLoopBudgetExceeded('input_cap')


def validate_count(frozen, messages, receipt):
    expected = count_request(frozen, messages)
    if receipt != expected:
        raise ValueError('packet_count_receipt_changed')
    admit_count(frozen['capacity_contract'], receipt)
    return receipt


def payload_for(frozen, messages):
    cap = frozen['capacity_contract']
    cfg = cap['generation_params']
    return dict(model=frozen['runtime_config']['model'],messages=normalize_chat_messages(messages),
        **{k:cfg[k] for k in ('temperature','top_p','max_tokens')},**deepcopy(cap['request_options']))
