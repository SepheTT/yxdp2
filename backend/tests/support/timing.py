"""Warm performance gates only; never use for timeout/deadline semantics."""
import os
import time

# Absolute wall-clock gates are calibrated on the reference machine that runs the
# local offline acceptance before every merge. Slower shared CI runners may set
# YXDP2_PERF_TIME_SCALE (>= 1) to scale only these time limits; correctness
# checks are never scaled.
SCALE_ENV = "YXDP2_PERF_TIME_SCALE"


def perf_time_scale():
    raw = os.environ.get(SCALE_ENV, "").strip()
    if not raw:
        return 1.0
    scale = float(raw)
    if not scale >= 1.0:
        raise ValueError(f"{SCALE_ENV} must be >= 1, got {raw!r}")
    return scale


def assert_warm_min_duration(testcase, operation, *, threshold, check_result):
    """Validate one warm-up and all three samples; time only the operation."""
    limit = threshold * perf_time_scale()
    check_result(operation())
    samples = []
    for _ in range(3):
        started = time.monotonic()
        result = operation()
        samples.append(time.monotonic() - started)
        check_result(result)
    testcase.assertLess(
        min(samples), limit,
        f"warm durations={samples!r}s; minimum must be < {limit}s "
        f"(threshold {threshold}s x scale {limit / threshold:g})",
    )
    return result
