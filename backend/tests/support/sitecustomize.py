"""Carry the same test isolation into Python subprocesses spawned by tests."""

import os

if os.getenv("YXDP2_TEST_MODE") == "1":
    from tests.support import test_env as _test_env  # noqa: F401
