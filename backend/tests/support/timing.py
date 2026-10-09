"""Warm performance gates only; never use for timeout/deadline semantics."""
import time


def assert_warm_min_duration(testcase, operation, *, threshold, check_result):
    """Validate one warm-up and all three samples; time only the operation."""
    check_result(operation())
    samples = []
    for _ in range(3):
        started = time.monotonic()
        result = operation()
        samples.append(time.monotonic() - started)
        check_result(result)
    testcase.assertLess(
        min(samples), threshold,
        f"warm durations={samples!r}s; minimum must be < {threshold}s",
    )
    return result
