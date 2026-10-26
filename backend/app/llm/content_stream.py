"""Read SSE lines with a content deadline independent of provider heartbeats."""
import json
import queue
import socket
import threading
import time

import httpx


class ContentIdleTimeout(httpx.ReadTimeout):
    pass


def _increment(line):
    """Return 'tool' for tool-call deltas, 'text' for other generation, else None."""
    if not line.startswith('data:'):
        return None
    try:
        chunk = json.loads(line[5:].strip())
    except (ValueError, TypeError):
        return None
    if not isinstance(chunk, dict) or not isinstance(chunk.get('choices'), list):
        return None
    kind = None
    for choice in chunk['choices']:
        delta = choice.get('delta') if isinstance(choice, dict) else None
        if not isinstance(delta, dict):
            continue
        calls = delta.get('tool_calls')
        for call in calls if isinstance(calls, list) else ():
            if not isinstance(call, dict):
                continue
            function = call.get('function')
            if call.get('id') or (isinstance(function, dict) and
                                  (function.get('name') or function.get('arguments'))):
                return 'tool'
        # Thinking output is real generation too; role/usage/finish events are not.
        if any(delta.get(key) for key in ('content', 'reasoning_content', 'reasoning')):
            kind = 'text'
    return kind


def _interrupt(response):
    """Wake a reader blocked on this response without releasing its fd."""
    stream = (getattr(response, 'extensions', None) or {}).get('network_stream')
    sock = stream.get_extra_info('socket') if stream is not None else None
    if sock is None:
        return False
    try:
        # The plain-socket shutdown keeps the fd allocated; SSLSocket.shutdown would
        # also drop its SSL object under the reader.
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except OSError:
        return False
    return True


def content_lines(response, *, idle_seconds, started, metrics, tool_idle_seconds=None, deadline=None):
    """A bounded reader lets the caller stop even while iter_lines is blocked.

    Once a tool call has started, the gap may grow to tool_idle_seconds: some
    providers stream the call's name, then hold its arguments and send them in
    one piece, so the wait grows with the argument length. The transport read
    timeout is <= the larger limit, bounding how long the reader of a read that
    cannot be interrupted stays in it. No request is replayed
    here: the caller owns retries, budgets and per-attempt auditing.
    """
    inbox = queue.Queue(maxsize=32)
    stopped = threading.Event()
    reader_done = threading.Event()

    def send(item):
        while not stopped.is_set():
            try:
                inbox.put(item, timeout=0.05)
                return
            except queue.Full:
                pass

    def read():
        try:
            for line in response.iter_lines():
                if stopped.is_set():
                    return
                send(('line', line, time.monotonic()))
            send(('end', None, time.monotonic()))
        except Exception as exc:
            send(('error', exc, time.monotonic()))
        finally:
            reader_done.set()

    reader = threading.Thread(target=read, name='llm-content-stream', daemon=True)
    last = started
    limit = idle_seconds
    metrics.update(first_content_ms=None, max_content_gap_ms=0)

    def gap(now):
        metrics['max_content_gap_ms'] = max(metrics['max_content_gap_ms'], int(max(0, now - last) * 1000))

    reader.start()
    try:
        while True:
            remaining = limit - (time.monotonic() - last)
            # A caller's overall deadline (monotonic) also ends a stream that keeps sending.
            if deadline is not None and deadline - time.monotonic() < remaining:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ContentIdleTimeout('llm_stream_deadline')
            if remaining <= 0:
                raise ContentIdleTimeout('llm_stream_content_idle_timeout')
            try:
                kind, value, received = inbox.get(timeout=remaining)
            except queue.Empty:
                if deadline is not None and time.monotonic() >= deadline:
                    raise ContentIdleTimeout('llm_stream_deadline') from None
                raise ContentIdleTimeout('llm_stream_content_idle_timeout') from None
            gap(received)
            if received - last >= limit:
                raise ContentIdleTimeout('llm_stream_content_idle_timeout')
            if kind == 'error':
                raise value
            if kind == 'end':
                return
            line = value.strip()
            kind = _increment(line)
            if kind:
                if kind == 'tool' and tool_idle_seconds:
                    limit = max(idle_seconds, tool_idle_seconds)
                if metrics['first_content_ms'] is None:
                    metrics['first_content_ms'] = int((received - started) * 1000)
                last = received
            yield value
    finally:
        gap(time.monotonic())
        stopped.set()
        # Never return while the reader is inside a read: the caller closes the
        # response and its client's pool next, and closing a socket another thread is
        # still reading frees its fd number, a concurrent open() reuses it, and the
        # pending TLS read then consumes that file's bytes. The interrupt makes the
        # reader leave at once; a read it cannot reach ends at the transport read
        # timeout.
        if not reader_done.is_set():
            _interrupt(response)
            reader_done.wait()
        response.close()
