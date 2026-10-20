"""Shared platform execution settings, independent of model/database configuration."""
import math
import os


MAX_ITERATION_CONCURRENCY = 8


def batch_concurrency():
    raw = os.getenv('BATCH_CONCURRENCY', '6')
    try:
        value = int(raw)
    except ValueError:
        raise ValueError('BATCH_CONCURRENCY must be an integer between 1 and 8') from None
    if not 1 <= value <= MAX_ITERATION_CONCURRENCY:
        raise ValueError('BATCH_CONCURRENCY must be an integer between 1 and 8')
    return value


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
