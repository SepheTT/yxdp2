"""Content-free provider classification and shared, bounded quota circuit.

Only explicit billing/account codes or exact documented messages stop a batch.
Rate limits and request validation errors retain their existing policies.
"""
from __future__ import annotations
import asyncio
import hashlib
import math
import random
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

import redis

import httpx

CODE = 'provider_quota_exhausted'
# Public texts (D): a bare 429 code cannot tell throttling from billing, so
# only explicit arrears/disabled codes mention the account.
MESSAGE = '模型服务暂时不可用，请稍后重试或联系管理员。'
WAITED_MESSAGE = '模型服务暂时不可用，已自动等待仍未恢复。请稍后重试，如持续出现请联系管理员检查服务和账户额度。'
ARREARS_MESSAGE = '模型账户余额不足，请联系管理员处理后继续。'
DISABLED_MESSAGE = '模型账户已停用，请联系管理员恢复。'
PUBLIC_MESSAGES = frozenset((MESSAGE, WAITED_MESSAGE, ARREARS_MESSAGE, DISABLED_MESSAGE))
_ARREARS_CODES = frozenset(('Arrearage', 'AccountOverdue', 'InsufficientBalance', 'billing_hard_limit_reached'))
_DISABLED_CODES = frozenset(('account_deactivated', 'AccountDisabled'))
COOLDOWN_SECONDS = 60
SYNC_WAIT_SECONDS = 150
CHAT_WAIT_SECONDS = 15
_wait_disabled = ContextVar('provider_quota_wait_disabled', default=None)
_WAITABLE_CODE = 'insufficient_quota'
_CODES = {
    'arrearage': 'Arrearage', 'insufficientquota': 'insufficient_quota',
    'accountoverdue': 'AccountOverdue', 'accountdeactivated': 'account_deactivated',
    'accountdisabled': 'AccountDisabled', 'billinghardlimitreached': 'billing_hard_limit_reached',
    'insufficientbalance': 'InsufficientBalance',
}
_MESSAGES = {
    'access denied, please make sure your account is in good standing.': 'Arrearage',
    'service suspended due to unpaid fees': 'AccountOverdue',
    'you exceeded your current quota, please check your plan and billing details.': 'insufficient_quota',
}

class ProviderQuotaExhausted(RuntimeError):
    code = CODE
    error_stage = CODE
    retryable = False
    def __init__(self, provider_code='circuit_open', status_code=None, *, request_sent=False, explicit_rejection=True,
                 waitable=False, waited=False, rejection=None):
        self.provider_code = provider_code if provider_code in _CODES.values() else 'circuit_open'
        self.status_code = status_code
        self.request_sent = request_sent
        self.explicit_rejection = explicit_rejection
        self.waitable = waitable
        # Whitelisted resend kind of the rejected response (see rejection_kind).
        self.rejection = rejection
        self.waited = False
        super().__init__(public_message(self.provider_code))
        if waited:
            self.mark_waited()

    def mark_waited(self):
        """Set only by a caller that really waited or resent before giving up."""
        self.waited = True
        self.args = (public_message(self.provider_code, waited=True),)

    @property
    def public_message(self):
        return str(self)


def public_message(provider_code, waited=False):
    if provider_code in _ARREARS_CODES:
        return ARREARS_MESSAGE
    if provider_code in _DISABLED_CODES:
        return DISABLED_MESSAGE
    return WAITED_MESSAGE if waited else MESSAGE


def quota_code(data):
    if not isinstance(data, dict): return None
    error = data.get('error', data)
    if not isinstance(error, dict): return None
    for field in ('code', 'type'):
        value = error.get(field)
        if isinstance(value, str):
            normalized = ''.join(c for c in value.lower() if c.isalnum())
            if normalized in _CODES: return _CODES[normalized]
    message = error.get('message')
    if isinstance(message, str): return _MESSAGES.get(message.strip().lower())
    return None


def provider_error_code_suffix(response):
    """Provider error code/type only (identifier-shaped), never the message text."""
    try:
        data = response.json()
    except Exception:  # noqa: BLE001 - non-JSON or streamed bodies carry no code
        return ''
    error = data.get('error', data) if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return ''
    parts = []
    for field in ('code', 'type'):
        value = error.get(field)
        if isinstance(value, (str, int)) and re.fullmatch(r'[A-Za-z0-9_.\-]{1,64}', str(value)):
            parts.append(f'; provider_{field}={value}')
    return ''.join(parts)


def audit_error_kind(error):
    return CODE if isinstance(error, ProviderQuotaExhausted) else type(error).__name__ if error else None


def audit_error_text(error):
    if error is None: return None
    if isinstance(error, ProviderQuotaExhausted):
        return f'{CODE}; provider_code={error.provider_code}; http_status={error.status_code}'
    if isinstance(error, httpx.HTTPStatusError):
        # A caller-created, content-free compatibility code is already safe.
        if str(error) == "response_format_rejected": return "response_format_rejected"
        return f'provider_http_error; http_status={error.response.status_code}' + provider_error_code_suffix(error.response)
    return str(error)[:500]


# Redis uses server TTLs (no cross-worker wall clock skew). The open marker
# survives the 60s gate: after expiry SET NX admits exactly one recovery probe.
_ADMIT = """
local reason = redis.call('GET', KEYS[1])
if not reason then return {1} end
if redis.call('SET', KEYS[2], ARGV[1], 'NX', 'EX', ARGV[2]) then return {2, reason} end
return {0, reason}
"""
_CLOSE = """
if redis.call('GET', KEYS[2]) == ARGV[1] then
 redis.call('DEL', KEYS[1], KEYS[2]); return 1
end
return 0
"""
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""
_lock = threading.Lock()
_local = {}

class QuotaCircuit:
    def __init__(self, redis_client=None, *, clock=time.monotonic, probe_seconds=600):
        self.redis = redis_client
        self.clock = clock
        self.probe_seconds = probe_seconds
        self.local = _local
        self.lock = _lock
    def keys(self, provider):
        key = hashlib.sha256(provider.encode()).hexdigest()
        return f'llm:quota:{{{key}}}:open', f'llm:quota:{{{key}}}:gate'
    def admit(self, provider):
        token = uuid.uuid4().hex
        # Redis is authoritative when available; local state is an outage fallback.
        if self.redis is not None:
            try:
                result = self.redis.eval(_ADMIT, 2, *self.keys(provider), token, self.probe_seconds)
            except (OSError, redis.exceptions.RedisError):
                result = None
            if result is not None:
                state, *reasons = result
                if state == 1:
                    with self.lock: self.local.pop(provider, None)
                    return None
                reason = reasons[0]
                if isinstance(reason, bytes):
                    reason = reason.decode('ascii', errors='replace')
                if state == 0:
                    raise ProviderQuotaExhausted(waitable=reason == _WAITABLE_CODE)
                with self.lock: self.local[provider] = (self.clock()+self.probe_seconds, token, reason)
                return token
        with self.lock:
            if provider not in self.local: return None
            until, _, reason = self.local[provider]
            now = self.clock()
            if until > now:
                raise ProviderQuotaExhausted(waitable=reason == _WAITABLE_CODE)
            self.local[provider] = (now+self.probe_seconds, token, reason)
            return token

    async def _admit_async(self, provider):
        loop = asyncio.get_running_loop()
        pending = loop.run_in_executor(None, self.admit, provider)
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            # The Redis operation may already own a probe. Clean up its token
            # when it returns, even if the waiting task has already exited.
            def release(done):
                if done.cancelled():
                    return
                try:
                    token = done.result()
                except Exception:
                    return
                if token is not None:
                    loop.run_in_executor(None, self.release_probe, provider, token)
            pending.add_done_callback(release)
            raise

    async def wait_or_admit_async(self, provider, wait_budget):
        async def admit_after_wait():
            delay, jittered = 1.0, False
            while True:
                await asyncio.sleep(delay)
                try:
                    token = await self._admit_async(provider)
                except ProviderQuotaExhausted as exc:
                    if not exc.waitable:
                        raise
                    delay, jittered = 1.0, False
                    continue
                if token is not None or jittered:
                    return token
                delay, jittered = random.uniform(0, 3), True

        deadline = self.clock() + wait_budget
        try:
            return await self._admit_async(provider)
        except ProviderQuotaExhausted as blocked:
            remaining = deadline - self.clock()
            if not blocked.waitable or remaining <= 0:
                raise
            try:
                async with asyncio.timeout(remaining):
                    return await admit_after_wait()
            except asyncio.TimeoutError:
                raise blocked from None

    def trip(self, provider, provider_code=CODE):
        token = uuid.uuid4().hex
        with self.lock: self.local[provider] = (self.clock()+COOLDOWN_SECONDS, token, provider_code)
        if self.redis is not None:
            try:
                pipe = self.redis.pipeline(transaction=True)
                # One day retains half-open semantics for long idle intervals.
                pipe.set(self.keys(provider)[0], provider_code, ex=86400)
                pipe.set(self.keys(provider)[1], token, ex=COOLDOWN_SECONDS)
                pipe.execute()
            except (OSError, redis.exceptions.RedisError):
                pass
    def success(self, provider, token):
        if token is None: return  # a late pre-trip success must never clear a trip
        if self.redis is not None:
            try: self.redis.eval(_CLOSE, 2, *self.keys(provider), token)
            except (OSError, redis.exceptions.RedisError):
                pass
        with self.lock:
            if self.local.get(provider, (None,None))[1] == token: self.local.pop(provider, None)

    def release_probe(self, provider, token):
        if token is None:
            return
        if self.redis is not None:
            try: self.redis.eval(_RELEASE, 1, self.keys(provider)[1], token)
            except (OSError, redis.exceptions.RedisError):
                pass
        with self.lock:
            state = self.local.get(provider)
            if state is not None and state[1] == token:
                self.local[provider] = (self.clock(), None, state[2])


@lru_cache(maxsize=8)
def _redis_client(url):
    return redis.Redis.from_url(url, socket_timeout=.2, socket_connect_timeout=.2,
        retry=redis.retry.Retry(redis.backoff.NoBackoff(), 0))


def circuit(settings):
    url = getattr(settings, 'redis_url', None)
    client = None
    if isinstance(url, str) and url:
        client = _redis_client(url)
    timeouts = [getattr(settings, name, 0) for name in ("llm_timeout_seconds", "chat_stream_timeout_seconds")]
    timeouts = [value for value in timeouts if isinstance(value, (int, float)) and math.isfinite(value)]
    probe_seconds = max(600, math.ceil(max(timeouts, default=0)) + 30)
    return QuotaCircuit(client, probe_seconds=probe_seconds)


def provider_identity(resolved, api_base):
    provider_id = getattr(resolved, 'provider_id', None)
    return provider_id if isinstance(provider_id, str) and provider_id else 'legacy:'+hashlib.sha256(api_base.encode()).hexdigest()


def check_response(response, breaker, provider):
    # No response/request text ever leaves this classifier.
    status = getattr(response, "status_code", None)
    if isinstance(status, int) and status >= 400:
        try:
            data = response.json()
            code = quota_code(data)
        except (ValueError, AttributeError, httpx.ResponseNotRead): code = None
        if code:
            breaker.trip(provider, code)
            processing = isinstance(data, dict) and bool(data.get('usage') or data.get('choices') or data.get('id'))
            raise ProviderQuotaExhausted(code, response.status_code, request_sent=True, explicit_rejection=not processing,
                                         rejection=rejection_kind(response))


_RESEND_CODES = {'insufficientquota': 'insufficient_quota', 'limitburstrate': 'limit_burst_rate'}
_PROCESSING_KEYS = ('usage', 'choices', 'id', 'output')


def rejection_kind(response):
    """Classify an explicit, unprocessed 429 that a caller may resend after waiting.

    Only a JSON 429 whose error code/type is a whitelisted resend code and that
    carries no processing sign qualifies; anything else (non-JSON, other status,
    billing/disabled codes, unknown codes) returns None and keeps its existing policy.
    """
    if getattr(response, 'status_code', None) != 429:
        return None
    try:
        data = response.json()
    except (ValueError, AttributeError, httpx.ResponseNotRead):
        return None
    error = data.get('error') if isinstance(data, dict) else None
    if not isinstance(error, dict) or any(key in part for part in (data, error) for key in _PROCESSING_KEYS):
        return None
    codes = [''.join(c for c in value.lower() if c.isalnum())
             for value in (error.get('code'), error.get('type')) if isinstance(value, str)]
    if any(code in _CODES and _CODES[code] != _WAITABLE_CODE for code in codes):
        return None
    kinds = {_RESEND_CODES[code] for code in codes if code in _RESEND_CODES}
    billing = quota_code(data)  # code/type or exact documented message
    # A recognised billing/disabled verdict or a conflicting classification wins over resending.
    if len(kinds) != 1 or (billing is not None and {billing} != kinds):
        return None
    return kinds.pop()


def _wait_or_admit(breaker, provider, wait_budget, *, check_wait=None):
    """Return the probe token, if any, and whether admission waited."""
    deadline = time.monotonic() + wait_budget
    try:
        return breaker.admit(provider), False
    except ProviderQuotaExhausted as blocked:
        if not blocked.waitable:
            raise
        delay, jittered = 1.0, False
        while (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(delay, remaining))
            if time.monotonic() >= deadline:
                break
            if check_wait is not None:
                from app.core.database import run_read_only_wait_check
                run_read_only_wait_check(check_wait)
            try:
                token = breaker.admit(provider)
            except ProviderQuotaExhausted as exc:
                if not exc.waitable:
                    raise
                delay, jittered = 1.0, False
                continue
            if time.monotonic() >= deadline:
                breaker.release_probe(provider, token)
                break
            if token is not None or jittered:
                return token, True
            # Only waiters released together need staggering. Recheck
            # admission after the jitter in case a fresh trip occurred.
            delay, jittered = random.uniform(0, 3), True
        raise


@contextmanager
def disable_wait():
    """Keep quota admission immediate while the caller owns a session lock."""
    scope = _wait_disabled.set(threading.get_ident())
    try:
        yield
    finally:
        _wait_disabled.reset(scope)


def wait_blocked():
    from app.core.database import holds_open_transaction

    return _wait_disabled.get() == threading.get_ident() or holds_open_transaction()


def guarded_post(client, url, *, settings, resolved=None, api_base='', stream=False,
                 wait_budget=SYNC_WAIT_SECONDS, deadline=None, check_wait=None, hard_deadline=None,
                 min_send_seconds=None, admission_deadline=None, resend=False, **kwargs):
    breaker = circuit(settings)
    provider = provider_identity(resolved, api_base)
    if wait_blocked():
        wait_budget = 0
    for limit in (deadline, hard_deadline):
        if limit is not None:
            wait_budget = min(wait_budget, limit - time.monotonic())
    token, waited = _wait_or_admit(breaker, provider, wait_budget, check_wait=check_wait)
    response = None
    try:
        if min_send_seconds is not None:
            # Opt-in pre-send check: after any admission wait or caller backoff,
            # recheck cancellation and send only with enough time left.
            if check_wait is not None:
                from app.core.database import run_read_only_wait_check
                run_read_only_wait_check(check_wait)
            # admission_deadline bounds sends that follow an admission wait or a caller's
            # resend wait (even when admitted at once), never the request itself.
            limits = [limit for limit in (deadline, hard_deadline, admission_deadline if waited or resend else None)
                      if limit is not None]
            if limits and min(limits) - time.monotonic() < min_send_seconds:
                raise TimeoutError('llm_call_deadline')
        if (waited or min_send_seconds is not None) and deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise httpx.ReadTimeout('llm_call_deadline')
            timeout = httpx.Timeout(kwargs['timeout'] if 'timeout' in kwargs else client.timeout)
            kwargs['timeout'] = httpx.Timeout(**{
                field: min(remaining, value) if value is not None else remaining
                for field, value in timeout.as_dict().items()
            })
        if hard_deadline is not None:
            if stream:
                raise ValueError('llm_retry_stream_forbidden')
            from app.llm.http_retry import post_before_deadline
            response = post_before_deadline(url, deadline=hard_deadline, **kwargs)
        else:
            response = (client.send(client.build_request('POST', url, **kwargs), stream=True)
                        if stream else client.post(url, **kwargs))
        if stream and response.status_code >= 400:
            response.read()  # Preserve the existing quota/error classifier.
        check_response(response, breaker, provider)
        status = getattr(response, 'status_code', None)
        if isinstance(status, int) and status < 400:
            breaker.success(provider, token)
            token = None
        return response
    except BaseException:
        if stream and response is not None:
            response.close()
        raise
    finally:
        breaker.release_probe(provider, token)


def find_quota_error(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, ProviderQuotaExhausted): return error
        error = getattr(error, 'original_error', None) or error.__cause__ or error.__context__
    return None
