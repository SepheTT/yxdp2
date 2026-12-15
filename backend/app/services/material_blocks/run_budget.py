"""Run-local admission at the actual transport boundary, including retries/QA."""
import hashlib
import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar

from app.llm.usage import cumulative_prompt_tokens

LIMITS = dict(max_supplement_rounds=2, max_supplement_calls=4, max_calls_per_round=2,
    max_qa_calls=1, max_kb_queries_total=3, max_prompt_tokens=48000,
    max_total_prompt_tokens=360000, max_outer_model_attempts=5,
    max_model_attempts_total=12, max_qa_model_attempts=6,
    max_run_seconds=900, stop_supplement_seconds=720,
    max_prefetch_seconds=45, max_prefetch_responses=128, max_prepared_chars=1000000)
# The attempt counts above fit prepared per-entry ledgers (report within ~3
# calls). Unledgered record runs read page by page: 30 calls stopped 3/5 real runs.
# Allow 60 alongside capacity recovery; time and cumulative input still bound them.
UNLEDGERED_MODEL_ATTEMPTS = 60
ACTIVE = ContextVar('patient_record_material_budget', default=None)

LEGACY_ESTIMATE = 'serialized-chars/v1-uncalibrated'
CAL3_ESTIMATE = 'cal3-b/v1'
# The calibrated registry route used config 277. Snapshots 278 and 279 differ
# only by credential rotation. Record calls disable thinking on this route.
_CAL3_MODEL_ID = 'llmm_20c2c065f6864a4aa8fc458d74c25c53'
_CAL3_ENDPOINT = 'ac6cbaa81ae0531b'
_CAL3_TEMPLATE_SHA = '8eb8e579012e052b70346f7ff5c2e2ca906c7fb7f35d807087249b467eac1880'
_CJK = re.compile(
    r'[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF'
    r'\U00020000-\U0002EE5F\U0002F800-\U0002FA1F\U00030000-\U0003347F'
    r'\u3040-\u30FF\u31F0-\u31FF\u1100-\u11FF\u3130-\u318F\uAC00-\uD7AF]'
)
_DIGIT = re.compile(r'[0-9]')


class BudgetExceeded(RuntimeError):
    pass


def target_estimate_policy(target, *, thinking_mode=None):
    resolved = getattr(target, 'resolved', target)
    name = getattr(target, 'model_name', None)
    mode = thinking_mode or getattr(target, 'qwen36_thinking_mode', None)
    capacity = getattr(resolved, 'model_capacity', None)
    packet = capacity.get('packet_v2') if isinstance(capacity, dict) else None
    template = packet.get('chat_template_identity') if isinstance(packet, dict) else None
    if (getattr(resolved, 'task_name', None) == 'patient_record_skill_run'
            and isinstance(name, str) and name.casefold() == 'qwen3.6-35b-a3b'
            and getattr(resolved, 'model_id', None) == _CAL3_MODEL_ID
            and getattr(resolved, 'api_base_fingerprint', None) == _CAL3_ENDPOINT
            and getattr(resolved, 'config_version', None) in (277, 278, 279)
            and mode == 'disabled' and isinstance(template, str)
            and hashlib.sha256(template.encode()).hexdigest() == _CAL3_TEMPLATE_SHA):
        return CAL3_ESTIMATE
    return LEGACY_ESTIMATE


def _counts(serialized):
    h = len(_CJK.findall(serialized))
    d = len(_DIGIT.findall(serialized))
    return h, len(serialized) - h - d, d


def _estimate(chars, policy, counts=None):
    if policy == CAL3_ESTIMATE:
        h, o, d = counts
        return (768178 * h + 281042 * o + 1363917 * d + 999999) // 1000000 + 562
    return (chars + 1) // 2 + 512


def estimate_tokens(payload, policy=LEGACY_ESTIMATE):
    serialized = json.dumps(payload, ensure_ascii=False)
    return _estimate(len(serialized), policy, _counts(serialized) if policy == CAL3_ESTIMATE else None)


def estimate_measurement(payload, policy):
    serialized = json.dumps(payload, ensure_ascii=False)
    h, o, d = counts = _counts(serialized)
    return dict(formula_version=policy, calibrated=policy == CAL3_ESTIMATE,
        chars=len(serialized), H=h, O=o, D=d, estimated_prompt_tokens=_estimate(len(serialized), policy, counts))


def input_fragment_chars(tokens, policy):
    """Initial character allowance; callers remeasure the actual assembled request."""
    return tokens * 1000000 // 1363917 if policy == CAL3_ESTIMATE else tokens * 2


class RunBudget:
    def __init__(self, limits=None, clock=time.monotonic, started=None, *, estimate_policy=LEGACY_ESTIMATE, payload_builder=None):
        self.limits = {**LIMITS, **(limits or {})}
        # Expanded declaration ceilings cannot enlarge a legacy run. New runs
        # override these four fields only from host-frozen runtime limits.
        for key in ('max_prompt_tokens', 'max_total_prompt_tokens', 'max_run_seconds', 'stop_supplement_seconds'):
            self.limits[key] = min(self.limits[key], LIMITS[key])
        self.clock = clock
        self.started = clock() if started is None else started
        self.prefetch_started = clock()
        self.responses = self.prepared_chars = self.kb_queries = 0
        self.host_kb_queries = 0
        self.supplement_rounds = self.supplement_calls = self.qa_calls = 0
        self.attempts = self.outer_attempts = self.qa_attempts = self.total_tokens = 0
        self.reason = None
        self.outer = True
        self.estimate_policy = estimate_policy
        self.last_input_estimate = None
        self.payload_builder = payload_builder

    def payload(self, messages, tools, options=None):
        options = options or {}
        if self.estimate_policy == CAL3_ESTIMATE and self.payload_builder is not None:
            return self.payload_builder(messages, tools, options)
        payload = dict(messages=messages, tools=tools)
        if options.get('response_format'):
            payload['response_format'] = options['response_format']
        return payload

    def estimate_tokens(self, payload):
        return estimate_tokens(payload, self.estimate_policy)

    def stop(self, reason):
        self.reason = reason
        raise BudgetExceeded(reason)

    def remaining(self):
        remaining = self.limits['max_run_seconds'] - (self.clock() - self.started)
        if remaining <= 0:
            self.stop('time_cap')
        return remaining

    def prefetch(self, chars=0):
        self.remaining()
        if self.clock() - self.prefetch_started >= self.limits['max_prefetch_seconds']:
            self.stop('prefetch_time_cap')
        if self.responses >= self.limits['max_prefetch_responses']:
            self.stop('prefetch_response_cap')
        if self.prepared_chars + chars > self.limits['max_prepared_chars']:
            self.stop('prefetch_storage_cap')
        self.responses += 1
        self.prepared_chars += chars

    def kb(self):
        if self.kb_queries >= self.limits['max_kb_queries_total']:
            self.stop('kb_query_cap')
        self.kb_queries += 1

    def supplement(self, names):
        self.remaining()
        if self.reason: self.stop(self.reason)
        if self.clock() - self.started >= self.limits['stop_supplement_seconds']:
            self.stop('supplement_time_cap')
        if self.supplement_rounds >= self.limits['max_supplement_rounds']:
            self.stop('supplement_round_cap')
        if len(names) > self.limits['max_calls_per_round'] or self.supplement_calls + len(names) > self.limits['max_supplement_calls']:
            self.stop('supplement_call_cap')
        if self.qa_calls + names.count('patient_record_qa') > self.limits['max_qa_calls']:
            self.stop('qa_call_cap')
        if self.kb_queries + names.count('search_skill_kb') > self.limits['max_kb_queries_total']:
            self.stop('kb_query_cap')
        self.supplement_rounds += 1
        self.supplement_calls += len(names)
        self.qa_calls += names.count('patient_record_qa')
        self.kb_queries += names.count('search_skill_kb')

    def admit(self, payload, *, outer=None, tokens=None):
        """``tokens`` is the owning tool loop's growth estimate for this request;
        the single-request ceiling always checks the whole payload."""
        self.remaining()
        if self.reason == 'provider_input_cap':
            self.stop(self.reason)
        outer = self.outer if outer is None else outer
        self.last_input_estimate = estimate_measurement(payload, self.estimate_policy)
        size = self.last_input_estimate['estimated_prompt_tokens']
        tokens = size if tokens is None else tokens
        for value, limit, reason in (
            (size, 'max_prompt_tokens', 'input_cap'),
            (self.total_tokens + tokens, 'max_total_prompt_tokens', 'cumulative_input_cap'),
            (self.attempts + 1, 'max_model_attempts_total', 'model_attempt_cap'),
            ((self.outer_attempts if outer else self.qa_attempts) + 1,
             'max_outer_model_attempts' if outer else 'max_qa_model_attempts',
             'outer_attempt_cap' if outer else 'qa_model_attempt_cap')):
            if value > self.limits[limit]:
                self.stop(reason)
        return tokens

    def reserve(self, payload, *, outer=None, tokens=None):
        outer = self.outer if outer is None else outer
        tokens = self.admit(payload, outer=outer, tokens=tokens)
        return self.reserve_admitted(tokens, outer=outer)

    def reserve_admitted(self, tokens, *, outer):
        # Fake dispatch has no HTTP boundary: its already admitted attempt
        # must be counted even when the response arrives at the deadline.
        self.attempts += 1
        self.outer_attempts += int(outer)
        self.qa_attempts += int(not outer)
        self.total_tokens += tokens
        return tokens

    def reconcile(self, reserved, usage):
        # Cumulative input uses measured prompt minus cache hits when reported,
        # otherwise it keeps this budget's existing reservation.
        # the single-request ceiling is the context window: the whole prompt.
        actual = (usage or {}).get('prompt_tokens')
        if type(actual) is int and actual > 0:
            self.total_tokens += cumulative_prompt_tokens(usage, reserved) - reserved
            if actual > self.limits['max_prompt_tokens'] or self.total_tokens > self.limits['max_total_prompt_tokens']:
                self.reason = 'provider_input_cap'

    def snapshot(self):
        return dict(limits=self.limits, counting=self.estimate_policy, input_estimate=self.last_input_estimate,
            attempts=self.attempts, outer_attempts=self.outer_attempts, qa_attempts=self.qa_attempts,
            input_tokens=self.total_tokens, supplement_rounds=self.supplement_rounds,
            supplement_calls=self.supplement_calls, qa_calls=self.qa_calls, kb_queries=self.kb_queries, host_kb_queries=self.host_kb_queries,
            prefetch_responses=self.responses, elapsed_seconds=self.clock()-self.started, reason=self.reason)


@contextmanager
def budget_scope(budget):
    token = ACTIVE.set(budget)
    try:
        yield budget
    finally:
        ACTIVE.reset(token)
