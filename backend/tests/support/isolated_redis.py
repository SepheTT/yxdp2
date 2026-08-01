"""A throwaway, single-use Redis on a random loopback port.

Queue-ownership tests have to exercise the real ARQ keys — the whole defect was
about which process reads which key — but they must never touch the developer's
Redis on 6379, where a stray write or an accidental key deletion would corrupt
live local state. Each instance gets its own port, its own data dir, no
persistence, and is torn down with the temporary directory.
"""

from __future__ import annotations

import atexit
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

#: Every instance that is currently running, so an abrupt end of the test
#: process still takes its throwaway servers with it. A leaked redis-server
#: outlives the run, holds a port, and is indistinguishable from a real service
#: to the next person who looks at the process list.
_LIVE_INSTANCES: set["IsolatedRedis"] = set()
_SHUTDOWN_HOOKS_INSTALLED = False


def _stop_all_live_instances() -> None:
    for instance in list(_LIVE_INSTANCES):
        try:
            instance.stop()
        except Exception:  # noqa: BLE001 - best effort during shutdown
            pass


def _install_shutdown_hooks() -> None:
    """Clean up on normal exit and on the signals a test runner is killed with.

    ``tearDown`` alone is not enough: a failure in ``setUp``, an interrupt, or a
    ``kill`` of the runner all skip it.
    """
    global _SHUTDOWN_HOOKS_INSTALLED
    if _SHUTDOWN_HOOKS_INSTALLED:
        return
    atexit.register(_stop_all_live_instances)
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            previous = signal.getsignal(signum)
        except (ValueError, OSError):  # pragma: no cover - non-main thread
            continue

        def handler(received, frame, _previous=previous, _signum=signum):
            _stop_all_live_instances()
            if callable(_previous) and _previous not in (signal.SIG_IGN, signal.SIG_DFL):
                _previous(received, frame)
                return
            signal.signal(_signum, signal.SIG_DFL)
            signal.raise_signal(_signum)

        try:
            signal.signal(signum, handler)
        except (ValueError, OSError):  # pragma: no cover - non-main thread
            continue
    _SHUTDOWN_HOOKS_INSTALLED = True


def redis_server_available() -> bool:
    return shutil.which("redis-server") is not None


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class IsolatedRedis:
    """Context manager yielding the port of a private redis-server."""

    def __init__(self, *, prefix: str = "doc-distill-redis-") -> None:
        self._prefix = prefix
        self._proc: subprocess.Popen | None = None
        self._data_dir: tempfile.TemporaryDirectory | None = None
        self.port: int = 0

    def start(self) -> int:
        _install_shutdown_hooks()
        self.port = free_tcp_port()
        self._data_dir = tempfile.TemporaryDirectory(prefix=self._prefix)
        data_dir = self._data_dir.name
        self._proc = subprocess.Popen(
            [
                "redis-server",
                "--port", str(self.port),
                "--bind", "127.0.0.1",
                "--protected-mode", "yes",
                "--save", "",
                "--appendonly", "no",
                "--dir", data_dir,
                "--logfile", str(Path(data_dir) / "redis.log"),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _LIVE_INSTANCES.add(self)
        # From here on every exit path must go through stop(): a readiness
        # timeout that simply raised would leave the server running.
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    raise RuntimeError("isolated redis-server exited before becoming ready")
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                        return self.port
                except OSError:
                    time.sleep(0.05)
            raise RuntimeError("isolated redis-server did not become ready in time")
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        """Idempotent, and never leaves the server behind because of a raise."""
        _LIVE_INSTANCES.discard(self)
        try:
            if self._proc is not None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:  # pragma: no cover
                    self._proc.kill()
                    self._proc.wait(timeout=10)
                self._proc = None
        finally:
            if self._data_dir is not None:
                self._data_dir.cleanup()
                self._data_dir = None

    def __enter__(self) -> "IsolatedRedis":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    def redis_settings(self):
        from arq.connections import RedisSettings

        return RedisSettings(host="127.0.0.1", port=self.port, database=0)
