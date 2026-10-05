"""Keep silent, host-validated encounter reports alive on Data Stream v1."""
import asyncio
from app.llm.data_stream_format import format_keepalive


async def with_keepalive(stream, interval=15):
    # Flush headers immediately; report content is still withheld until gated.
    pending = asyncio.create_task(anext(stream))
    try:
        yield format_keepalive()
        while True:
            while not (await asyncio.wait({pending}, timeout=interval))[0]:
                yield format_keepalive()
            try:
                yield pending.result()
            except StopAsyncIteration:
                break
            pending = asyncio.create_task(anext(stream))
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            try:
                await pending
            except (asyncio.CancelledError, StopAsyncIteration):
                pass
        await stream.aclose()
