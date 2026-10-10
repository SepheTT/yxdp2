"""One allowlisted timing receipt per call; never retain payloads or URLs."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import time
from typing import Any

current_timing: ContextVar[dict[str, Any] | None] = ContextVar("ocr_timing", default=None)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def set_page_count(count: int) -> None:
    receipt = current_timing.get()
    if receipt is not None:
        receipt["page_count"] = count


@contextmanager
def stage(name: str):
    started = time.monotonic()
    try:
        yield
    finally:
        receipt = current_timing.get()
        if receipt is not None:
            receipt[name + "_seconds"] = round(
                receipt.get(name + "_seconds", 0.0) + time.monotonic() - started, 6
            )


def poll_attempt(*, result: bool = False) -> None:
    receipt = current_timing.get()
    if receipt is not None:
        key = "result_poll_count" if result else "poll_count"
        receipt[key] = receipt.get(key, 0) + 1


async def poll_sleep(seconds: float) -> None:
    import asyncio

    with stage("poll_sleep"):
        await asyncio.sleep(seconds)
