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


def stream_content_idle_seconds():
    try:
        value = float(os.getenv('LLM_STREAM_CONTENT_IDLE_SECONDS', '20'))
    except ValueError:
        raise ValueError('LLM_STREAM_CONTENT_IDLE_SECONDS must be positive and finite') from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError('LLM_STREAM_CONTENT_IDLE_SECONDS must be positive and finite')
    return value
