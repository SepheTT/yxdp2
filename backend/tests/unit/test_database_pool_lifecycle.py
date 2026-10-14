"""One process pool owner, including concurrent lazy initialization."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import MagicMock, patch

from app.core import database as db


class PoolLifecycleTests(unittest.TestCase):
    def test_explicit_startup_reuses_lazy_pool_and_closes_once(self):
        with patch.object(db, '_pool', None), patch.object(db, 'ConnectionPool') as create:
            lazy = db.get_pool()
            self.assertIs(db.init_pool(), lazy)
            create.assert_called_once()
            db.close_pool()
            db.close_pool()
            lazy.close.assert_called_once()
            self.assertIsNone(db._pool)

    def test_concurrent_first_use_has_one_pool_owner(self):
        start = Barrier(8)
        release = Event()
        created = Event()
        lock = Lock()
        pools = []

        def create(*args, **kwargs):
            pool = MagicMock()
            with lock:
                pools.append(pool)
            created.set()
            if not release.wait(5):
                raise AssertionError('pool constructor was not released')
            return pool

        def acquire():
            start.wait(timeout=5)
            return db.get_pool()

        with patch.object(db, '_pool', None), patch.object(db, 'ConnectionPool', side_effect=create):
            with ThreadPoolExecutor(max_workers=8) as executor:
                futures = [executor.submit(acquire) for _ in range(8)]
                try:
                    self.assertTrue(created.wait(5))
                finally:
                    release.set()
                owners = [f.result(timeout=5) for f in futures]
            self.assertEqual(len(pools), 1)
            self.assertTrue(all(owner is pools[0] for owner in owners))
            db.close_pool()
            pools[0].close.assert_called_once()

    def test_constructor_failure_leaves_no_pool_and_next_call_can_initialize(self):
        pool = MagicMock()
        with patch.object(db, '_pool', None), patch.object(db, 'ConnectionPool', side_effect=[RuntimeError('startup failure'), pool]):
            with self.assertRaisesRegex(RuntimeError, 'startup failure'):
                db.get_pool()
            self.assertIsNone(db._pool)
            self.assertIs(db.get_pool(), pool)
            db.close_pool()
            pool.close.assert_called_once()
