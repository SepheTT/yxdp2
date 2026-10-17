"""A search that only returns what this run already delivered tells the model to stop rephrasing."""
from tests.support import test_env  # noqa: F401
import unittest
from types import SimpleNamespace

from app.services.tool_runtime.search_skill_kb_tool import remember_returned


def hits(*ids):
    return [dict(source_chunk_id=i, content='合成原文') for i in ids]


class NothingNewTests(unittest.TestCase):
    def test_only_a_search_with_no_new_chunk_is_nothing_new(self):
        ctx = SimpleNamespace()
        self.assertFalse(remember_returned(ctx, hits('a', 'b')))
        self.assertFalse(remember_returned(ctx, hits('b', 'c')))  # partly new
        self.assertTrue(remember_returned(ctx, hits('a', 'c')))
        self.assertFalse(remember_returned(ctx, hits()))
        self.assertFalse(remember_returned(None, hits('a')))

    def test_chunks_delivered_by_a_read_count_as_already_returned(self):
        ctx = SimpleNamespace()
        remember_returned(ctx, hits('row1', 'row2'))  # a whole-table read
        self.assertTrue(remember_returned(ctx, hits('row2')))

    def test_runs_do_not_share_what_they_have_seen(self):
        one, other = SimpleNamespace(), SimpleNamespace()
        remember_returned(one, hits('a'))
        self.assertFalse(remember_returned(other, hits('a')))


if __name__ == '__main__':
    unittest.main()
