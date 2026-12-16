"""Shared platform execution settings, independent of model/database configuration."""
import math
import os


MAX_ITERATION_CONCURRENCY = 8
# Runs executed in-process at once (general_task_service._EXECUTOR).
GENERAL_TASK_WORKERS = 4
# Connections kept free for page requests, heartbeats and per-call audit writes.
POOL_HEADROOM = 10


def batch_concurrency():
    raw = os.getenv('BATCH_CONCURRENCY', '6')
    try:
        value = int(raw)
    except ValueError:
        raise ValueError('BATCH_CONCURRENCY must be an integer between 1 and 8') from None
    if not 1 <= value <= MAX_ITERATION_CONCURRENCY:
        raise ValueError('BATCH_CONCURRENCY must be an integer between 1 and 8')
    return value


def run_pool_floor():
    """Each running batch holds one connection plus one per in-flight object for the
    whole object run (model calls included), so the pool must cover every worker's
    batch at full concurrency or page requests and the batch itself starve."""
    return GENERAL_TASK_WORKERS * (batch_concurrency() + 1) + POOL_HEADROOM


def _positive_seconds(name, default):
    try:
        value = float(os.getenv(name, default))
    except ValueError:
        raise ValueError(f'{name} must be positive and finite') from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name} must be positive and finite')
    return value


def stream_content_idle_seconds():
    return _positive_seconds('LLM_STREAM_CONTENT_IDLE_SECONDS', '20')


def stream_tool_args_idle_seconds():
    """Gap allowed after a tool call starts; providers may send its arguments at once."""
    return _positive_seconds('LLM_STREAM_TOOL_ARGS_IDLE_SECONDS', '120')


REJECTION_REQUEUE_CODES = ('insufficient_quota', 'limit_burst_rate')


def rejection_requeue_codes():
    """429 codes whose explicit rejections a tool call may wait out and resend.

    Empty (the default) keeps every 429 terminal as before. Enabling a code
    accepts that the provider might bill a rejected request.
    """
    raw = os.getenv('LLM_REJECTION_REQUEUE_CODES', '')
    codes = frozenset(part.strip() for part in raw.split(',') if part.strip())
    if not codes <= frozenset(REJECTION_REQUEUE_CODES):
        raise ValueError('LLM_REJECTION_REQUEUE_CODES may only list insufficient_quota, limit_burst_rate')
    return codes
