import socket
import threading
import time
from contextlib import closing
from unittest import TestCase

from app.llm.content_stream import ContentIdleTimeout, content_lines


class BlockingResponse:
    """Yields lines, then blocks in 'read' until the socket is shut down."""

    def __init__(self, lines, interruptible=True, read_timeout=10):
        self.lines = lines
        self.read_timeout = read_timeout
        self.wake = threading.Event()
        self.in_read = threading.Event()
        self.left_read = threading.Event()
        self.close_while_reading = False
        self.closes = 0
        self.sock, self.peer = socket.socketpair()
        if interruptible:
            stream = type('Stream', (), {'get_extra_info': lambda _, name: self.sock if name == 'socket' else None})()
            self.extensions = {'network_stream': stream}
            threading.Thread(target=self._watch, daemon=True).start()
        else:
            self.extensions = {}

    def _watch(self):
        # A shutdown makes the peer side see EOF; translate it into waking the read.
        try:
            while self.peer.recv(1):
                pass
        except OSError:
            pass
        self.wake.set()

    def iter_lines(self):
        yield from self.lines
        self.in_read.set()
        self.wake.wait(self.read_timeout)
        self.left_read.set()
        raise OSError('connection shut down')

    def close(self):
        if self.in_read.is_set() and not self.left_read.is_set():
            self.close_while_reading = True
        self.closes += 1
        self.sock.close()
        self.peer.close()


class CloseOrder(TestCase):
    def test_done_then_break_closes_only_after_the_reader_left_its_read(self):
        resp = BlockingResponse(['data: {"choices":[{"delta":{"content":"hi"}}]}', 'data: [DONE]'])
        with closing(content_lines(resp, idle_seconds=5, started=time.monotonic(), metrics={})) as lines:
            for line in lines:
                if line == 'data: [DONE]':
                    break
        self.assertTrue(resp.in_read.is_set())
        self.assertFalse(resp.close_while_reading)
        self.assertEqual(resp.closes, 1)

    def test_idle_timeout_still_cuts_and_closes_after_the_reader_left(self):
        resp = BlockingResponse([])
        started = time.monotonic()
        with self.assertRaises(ContentIdleTimeout):
            with closing(content_lines(resp, idle_seconds=0.3, started=started, metrics={})) as lines:
                list(lines)
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(resp.close_while_reading)
        self.assertEqual(resp.closes, 1)

    def test_uninterruptible_read_is_out_before_the_caller_closes(self):
        # The caller closes the response (and its client's pool) as soon as the stream
        # returns; with no way to interrupt the read, the stream must not return while
        # the reader is still inside it. The read ends at the transport read timeout.
        resp = BlockingResponse(['data: [DONE]'], interruptible=False, read_timeout=0.5)
        started = time.monotonic()
        try:
            with closing(content_lines(resp, idle_seconds=5, started=started, metrics={})) as lines:
                for line in lines:
                    break
        finally:
            resp.close()   # as general_task_service does in its finally
        self.assertTrue(resp.left_read.is_set())
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(resp.close_while_reading)
        self.assertEqual(resp.closes, 2)   # the stream's own close, then the caller's
